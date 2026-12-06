"""Base classes and metaclass used to build the pychpp models."""

import pathlib
import sys
from copy import copy, deepcopy
from typing import Optional, Type, Dict, Any
import xml.etree.ElementTree as ElementTree
from datetime import datetime, date
from types import UnionType
from typing import get_type_hints, get_origin, Union, get_args

from pygments import format as pygments_format
from pygments import highlight
from pygments.formatters import NullFormatter, Terminal256Formatter
from pygments.lexers import XmlLexer
from pygments.style import Style
from pygments.token import Comment, Keyword, Name, Operator, String, Text

import pychpp.chpp as _chpp
from pychpp.models.ht_version import HTVersionConstraint, HTVersion
from pychpp.models.ht_xml import HTXml
from pychpp.models.ht_field import HTBaseField, HTField, HTAliasField, HTProxyField
from pychpp.models.ht_init_var import HTInitVar


class _HTTreeStyle(Style):
    """Pygments style for `HTModel.show_tree`: one fixed color per element kind."""

    styles = {
        Text: '',
        Comment: 'ansibrightblack',
        Operator: 'ansibrightblack',
        Name.Class: 'bold ansicyan',
        Name.Variable: 'ansicyan',
        Keyword.Type: 'ansimagenta',
        String: 'ansigreen',
    }


class MetaHTModel(type):
    """Metaclass registering the ht_init_vars and ht_fields of each model class.

    Fields and init vars declared in a class and its ancestors are gathered
    in the `_ht_fields` and `_ht_init_vars` class attributes.

    """
    def __new__(cls, name, bases, dict_):
        """Create the class and register its fields and init vars."""
        dict_['_ht_fields'] = dict()
        dict_['_ht_init_vars'] = dict()

        # Inherit _ht_fields and _ht_init_vars attributes from HTModel ancestors
        for b in bases:
            if issubclass(b, HTModel):
                dict_['_ht_fields'].update(b.__dict__['_ht_fields'])
                dict_['_ht_init_vars'].update(b.__dict__['_ht_init_vars'])

        # Allow _ht_fields attributes and _ht_init_vars attributes to be overridden
        # Remove then add to ensure that overridden attributes are at the end of the dict
        for attr_name, attr_value in dict_.items():
            if isinstance(attr_value, HTBaseField):
                dict_['_ht_fields'].pop(attr_name, None)
                dict_['_ht_fields'][attr_name] = attr_value
            if isinstance(attr_value, HTInitVar):
                dict_['_ht_init_vars'].pop(attr_name, None)
                dict_['_ht_init_vars'][attr_name] = attr_value

        return super().__new__(cls, name, bases, dict_)


class HTModel(metaclass=MetaHTModel):
    """Base class of every pychpp model.

    Attributes are declared as class attributes using HTField, HTAliasField
    and HTProxyField (mapping to xml data) or HTInitVar (request parameters).

    """

    SOURCE_FILE: str
    METHOD: str = 'GET'
    LAST_VERSION: str
    URL_PATH: Optional[str] = None
    XML_PREFIX: str = ''
    XML_FILTER: str = ''

    _ht_fields: Dict[str, HTField | HTAliasField]
    _ht_init_vars: Dict[str, HTInitVar]

    @classmethod
    def is_optional_attrib(cls, attrib: str) -> bool:
        """Check if an attribute is optional according to its typehint.

        Args:
            attrib: Name of the attribute to check.

        Returns:
            True if the attribute's typehint includes None.

        """
        typehint = get_type_hints(cls).get(attrib)
        return get_origin(typehint) in (Union, UnionType) and type(None) in get_args(typehint)

    @classmethod
    def get_type(cls, attrib: str) -> Any:
        """Return the attribute type from its typehint.

        Args:
            attrib: Name of the attribute.

        Returns:
            The type of the attribute (None included in Optional types is stripped).

        """
        typehint = get_type_hints(cls).get(attrib)

        _type = typehint
        if cls.is_optional_attrib(attrib):
            _type = list(*{get_args(typehint)}.difference({type(None)}))[0]

        _type = _type if get_origin(_type) is None else get_origin(_type)

        return _type

    @classmethod
    def get_item_type(cls, attrib: str) -> Any:
        """Return the item type if the attribute's type is a list, else None.

        Args:
            attrib: Name of the attribute.

        Returns:
            The type of the list items, or None if the attribute is not a list.

        """
        if cls.get_type(attrib) is not list:
            return None

        else:
            typehint = get_type_hints(cls).get(attrib)

            if cls.is_optional_attrib(attrib):
                list_hint = list(*{get_args(typehint)}.difference({type(None)}))[0]
            else:
                list_hint = typehint

            list_arg = get_args(list_hint)

            if not list_arg or get_origin(list_arg[0]) in (Union, UnionType, Optional):
                raise ValueError("HTModel does not support list typehint without argument, "
                                 "nor Union or Optional arguments")

            else:
                return list_arg[0]

    def __init__(self,
                 chpp: "_chpp.CHPPBase | _chpp.CHPPXml | _chpp.CHPP",
                 data: Optional[ElementTree.Element] = None,
                 version: Optional[str] = None,
                 xml_prefix: Optional[str] = None,
                 suppl_attrs: Optional[dict] = None,
                 **kwargs: Any,
                 ):
        """Instantiate a new HTModel object.

        Args:
            chpp: A CHPP instance instantiated with credentials to connect to the CHPP API.
            data: Xml data to parse. If given, no request is sent to the CHPP API.
            version: Xml file version to fetch.
            xml_prefix: Default prefix added to the tag names used to parse the xml data.
            suppl_attrs: Attributes dynamically added to the instance.
            **kwargs: Additional request parameters mapped to HTInitVar attributes.

        """
        if not isinstance(chpp, _chpp.CHPPBase):
            raise ValueError("chpp must be a CHPP instance")

        elif not isinstance(data, ElementTree.Element) and data is not None:
            raise ValueError("data must be an xml.etree.ElementTree.Element instance")

        elif data is None and getattr(self, 'SOURCE_FILE', None) is None:
            raise ValueError("data cannot be 'None' when class attribute 'SOURCE_FILE' is unset")

        self._chpp = chpp
        self._data = data
        self._url = ''
        self._requests_args = dict()

        self.version = (HTVersion(version)
                        if version is not None
                        else HTVersion(self.LAST_VERSION))
        self.xml_prefix = xml_prefix if xml_prefix is not None else self.XML_PREFIX

        # Dynamically create supplementary attributes
        if suppl_attrs is not None:
            for attr_name, attr_value in suppl_attrs.items():
                setattr(self, attr_name, attr_value)

        # if data is None, fetch data on Hattrick
        if self._data is None:
            self._fetch(**kwargs)

        # Once data is obtained, transform HTField to actual values
        self._transform_fields()

    def _fetch(self, **kwargs: Any):

        # data is fetched using ht_init_vars attribute as query parameters
        for attr, ht_init_var in self._ht_init_vars.items():

            ht_init_var.value = kwargs.get(ht_init_var.init_arg, None)

            if ht_init_var.value is None and not self.is_optional_attrib(attr):
                raise ValueError(f"{ht_init_var.init_arg} argument has to be set "
                                 f"as {attr} is not optional")
            elif ht_init_var.value is None:
                ht_init_var.value = ht_init_var.default

            # query parameters are parsed according to their typehints before requesting
            if ht_init_var.value is not None:

                type_ = self.get_type(attr)
                if type_ in (str, int):
                    ht_init_var.value = str(ht_init_var.value)
                elif type_ == date:
                    ht_init_var.value = HTXml.ht_date_to_text(ht_init_var.value)
                elif type_ == datetime:
                    ht_init_var.value = HTXml.ht_datetime_to_text(ht_init_var.value)

                self._requests_args[ht_init_var.param] = ht_init_var.value

            setattr(self, attr, ht_init_var.value)

        # self._data is filled with the file returned by the API call
        self._data = self._chpp.request(file=self.SOURCE_FILE,
                                        method=self.METHOD,
                                        version=self.version.as_string,
                                        **self._requests_args,
                                        )

    def _transform_fields(self):

        # Fill attributes according to class attributes referencing a HTBaseField instance

        for field_name, field in self._ht_fields.items():

            proxy_path = ''

            # HTProxyField allow to reference a value according to another HTField attribute
            # (instead of giving the actual xml path)
            if isinstance(field, HTProxyField):
                field: HTProxyField

                proxy_path = field.xml_prefix
                target_cls = field.cls
                target_field = copy(field)
                if field.attr_name is None:
                    field.attr_name = field_name

                previous_xml_prefix = ''
                for level in field.attr_name.split('.'):
                    type_ = target_cls.get_type(level)
                    target_field = copy(getattr(target_cls, level))
                    if proxy_path and proxy_path[-1] != '/':
                        proxy_path += '/'
                    proxy_path += previous_xml_prefix + target_field.path
                    previous_xml_prefix = (target_field.xml_prefix
                                           if target_field.xml_prefix is not None
                                           else '')

                    if issubclass(type_, HTModel):
                        target_cls = type_

                target_field.suppl_attrs = field.suppl_attrs
                field = target_field

            if isinstance(field, HTField):

                field: HTField

                if (field.version is None
                        or HTVersionConstraint(field.version).is_valid(self.version)):

                    f_type = self.get_type(field_name)
                    f_item_type = self.get_item_type(field_name)
                    f_is_optional = True if self.is_optional_attrib(field_name) else False
                    path = proxy_path if proxy_path else field.path
                    xml_path = self.xml_prefix + self.XML_FILTER + path
                    xml_node = self._data.find(xml_path)
                    suppl_attrs = {k: getattr(self, v) for k, v in field.suppl_attrs.items()}

                    # instance attribute set to transformed value
                    # according to typehint
                    if f_type is list:

                        if xml_node is None:
                            if not f_is_optional:
                                raise ValueError(f"{self.__class__} : "
                                                 f"non optional field {field} returned 'None'")
                            else:
                                setattr(self, field_name, list())
                                continue

                        if f_item_type is str:
                            setattr(self, field_name, HTXml.ht_str_items(xml_node, field.items))
                        elif issubclass(f_item_type, HTModel):
                            f_item_type: Type[HTModel]
                            setattr(self,
                                    field_name,
                                    [f_item_type(chpp=self._chpp,
                                                 data=i,
                                                 version=self.version.as_string,
                                                 xml_prefix=field.xml_prefix,
                                                 suppl_attrs=suppl_attrs,
                                                 )
                                     for i in HTXml.iter_data_items(xml_node, field.items)])
                        else:
                            raise ValueError(f"unsupported type '{f_item_type}' for list item")

                    else:

                        if xml_node is None:
                            if not f_is_optional:
                                raise ValueError(f"{self.__class__} : "
                                                 f"non optional field {field} returned 'None'")
                            else:
                                setattr(self, field_name, None)
                                continue

                        if f_type is int:
                            setattr(self, field_name, HTXml.ht_int(xml_node, attrib=field.attrib))

                        elif f_type is str:
                            setattr(self, field_name, HTXml.ht_str(xml_node, attrib=field.attrib))

                        elif f_type is float:
                            setattr(self,
                                    field_name,
                                    HTXml.ht_float(xml_node, attrib=field.attrib))

                        elif f_type is bool:
                            setattr(self, field_name, HTXml.ht_bool(xml_node, attrib=field.attrib))

                        elif f_type is datetime and self.is_optional_attrib(field_name):
                            setattr(self,
                                    field_name,
                                    HTXml.ht_datetime_from_text(xml_node, attrib=field.attrib))

                        elif f_type is datetime:
                            setattr(self,
                                    field_name,
                                    HTXml.opt_ht_datetime_from_text(xml_node, attrib=field.attrib))

                        # if the type is HTModel class, attribute will refer
                        # to another HTModel object
                        elif issubclass(f_type, HTModel):
                            setattr(self, field_name, f_type(chpp=self._chpp,
                                                             data=xml_node,
                                                             version=self.version.as_string,
                                                             xml_prefix=field.xml_prefix,
                                                             suppl_attrs=suppl_attrs,
                                                             ))

                        else:
                            raise ValueError(f"type hint '{f_type}' no implemented")

                else:
                    setattr(self, field_name, None)

            elif isinstance(field, HTAliasField):
                field: HTAliasField
                setattr(self, field_name, getattr(self, field.target))

    def show_xml(self, color: Optional[bool] = None):
        """Print the underlying xml data, pretty-printed and syntax highlighted.

        The xml data is indented and highlighted with pygments before being printed
        to stdout.

        Args:
            color: Whether to emit ANSI colors. If `None` (the default), colors are
                emitted only when stdout is a terminal.

        """
        data = deepcopy(self._data)
        ElementTree.indent(data)
        xml_string = HTXml.to_string(data)

        if color is None:
            color = sys.stdout.isatty()

        formatter = Terminal256Formatter() if color else NullFormatter()
        print(highlight(xml_string, XmlLexer(), formatter), end='')

    def show_tree(self, max_depth: int = 5, color: Optional[bool] = None):
        """Print the tree of the model attributes and their values.

        Args:
            max_depth: Maximum depth of the displayed tree, the root being depth 0
                (default 5). Deeper nodes are replaced by '...'.
            color: Whether to emit ANSI colors. If `None` (the default), colors are
                emitted only when stdout is a terminal.

        """
        if color is None:
            color = sys.stdout.isatty()

        formatter = (Terminal256Formatter(style=_HTTreeStyle) if color
                     else NullFormatter())

        def _type_str(typehint) -> str:
            origin = get_origin(typehint)
            if origin in (Union, UnionType):
                args = [a for a in get_args(typehint) if a is not type(None)]
                inner = ' | '.join(_type_str(a) for a in args)
                return f"Optional[{inner}]" if type(None) in get_args(typehint) else inner
            if origin is list:
                return f"List[{_type_str(get_args(typehint)[0])}]"
            if isinstance(typehint, type):
                return typehint.__name__
            return str(typehint)

        def _trunc(text: str, limit: int = 80) -> str:
            return text if len(text) <= limit else text[:limit - 3] + '...'

        lines = [[(Name.Class, self.__class__.__name__)]]

        def _walk(obj: 'HTModel', prefix: str, depth: int, seen: set):
            fields = list(obj._ht_fields.items())
            for index, (name, _) in enumerate(fields):
                last = index == len(fields) - 1
                connector = '└── ' if last else '├── '
                child_prefix = prefix + ('    ' if last else '│   ')
                value = getattr(obj, name, None)
                type_str = _type_str(get_type_hints(obj.__class__).get(name))
                head = [(Comment, prefix + connector), (Name.Variable, name),
                        (Operator, ': '), (Keyword.Type, type_str)]

                if isinstance(value, HTModel):
                    if depth >= max_depth or id(value) in seen:
                        lines.append(head + [(Operator, ' = '), (Comment, '...')])
                    else:
                        lines.append(head)
                        _walk(value, child_prefix, depth + 1, seen | {id(value)})

                elif isinstance(value, list):
                    item_type = obj.get_item_type(name)
                    if isinstance(item_type, type) and issubclass(item_type, HTModel):
                        lines.append(head + [(Text, f' ({len(value)} items)')])
                        if depth < max_depth:
                            for j, item in enumerate(value):
                                last_item = j == len(value) - 1
                                conn = '└── ' if last_item else '├── '
                                item_prefix = child_prefix + ('    ' if last_item else '│   ')
                                if id(item) in seen:
                                    lines.append([(Comment, f'{child_prefix}{conn}[{j}]: ...')])
                                else:
                                    lines.append([(Comment, f'{child_prefix}{conn}[{j}]: '),
                                                  (Keyword.Type, item.__class__.__name__)])
                                    _walk(item, item_prefix, depth + 1, seen | {id(item)})
                        else:
                            lines.append([(Comment, f'{child_prefix}└── ...')])
                    else:
                        lines.append(head + [(Operator, ' = '),
                                             (String, _trunc(repr(value)))])

                else:
                    lines.append(head + [(Operator, ' = '),
                                         (String, _trunc(repr(value)))])

        _walk(self, '', 1, {id(self)})

        for tokens in lines:
            rendered = pygments_format(tokens, formatter)
            sys.stdout.write(rendered if rendered.endswith('\n') else rendered + '\n')

    def _save_as_xml(self, path: Optional[pathlib.Path] = None, filename: Optional[str] = None):
        """Save the fetched xml data to a file.

        Args:
            path: Directory in which the file is saved (current directory if None).
            filename: Name of the file (generated from the request arguments if None).

        """
        if path is None:
            path = pathlib.Path.cwd()

        if filename is None:
            args = {'file': self.SOURCE_FILE, 'version': self.version.as_string}
            args.update(sorted(self._requests_args.items()))
            filename = '&'.join(f"{k}={v}" for k, v in args.items()) + '.xml'

        with open(path / filename, mode='w') as f:
            f.write(HTXml.to_string(self._data))

    def __repr__(self):
        desc = ''

        if getattr(self, 'name', None) is not None:
            desc += f"{getattr(self, 'name')} "
        elif getattr(self, 'login_name', None) is not None:
            desc += f"{getattr(self, 'login_name')} "

        if getattr(self, 'ht_id', None) is not None:
            desc += f"({getattr(self, 'ht_id')})"
        elif getattr(self, 'id', None) is not None:
            desc += f"({getattr(self, 'id')})"

        desc = desc.strip()

        if desc:
            desc = f" - {desc}"

        return f"<{self.__class__.__name__} object{desc}>"
