"""Tests for the HTModel base class."""

import sys

from pychpp import CHPP


def test_show_xml_prints_pretty_xml_without_colors_when_not_tty(mocked_chpp: 'CHPP', capsys):
    achievements = mocked_chpp.xml_achievements(user_id=1728698, version='1.4')

    achievements.show_xml()

    out = capsys.readouterr().out
    assert '<HattrickData>' in out
    assert '<FileName>achievements.xml</FileName>' in out
    assert '\n' in out  # pretty-printed on several lines
    assert '\x1b[' not in out  # no ANSI colors outside a terminal


def test_show_xml_emits_colors_on_tty(mocked_chpp: 'CHPP', capsys, monkeypatch):
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: True)
    achievements = mocked_chpp.xml_achievements(user_id=1728698, version='1.4')

    achievements.show_xml()

    out = capsys.readouterr().out
    assert '\x1b[' in out  # ANSI color codes
    assert 'achievements.xml' in out


def test_show_xml_forced_color_outside_tty(mocked_chpp: 'CHPP', capsys):
    achievements = mocked_chpp.xml_achievements(user_id=1728698, version='1.4')

    achievements.show_xml(color=True)

    out = capsys.readouterr().out
    assert '\x1b[' in out  # ANSI color codes even though stdout is not a terminal
    assert 'achievements.xml' in out


def test_show_xml_color_disabled_on_tty(mocked_chpp: 'CHPP', capsys, monkeypatch):
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: True)
    achievements = mocked_chpp.xml_achievements(user_id=1728698, version='1.4')

    achievements.show_xml(color=False)

    out = capsys.readouterr().out
    assert '\x1b[' not in out
    assert 'achievements.xml' in out


def test_show_tree_structure(mocked_chpp: 'CHPP', capsys):
    achievements = mocked_chpp.xml_achievements(user_id=1728698, version='1.4')

    achievements.show_tree()

    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == 'Achievements'
    assert any(line.startswith(('├── ', '└── ')) for line in lines[1:])
    assert 'max_points: int = 740' in out
    assert 'achievements: List[Achievement] (46 items)' in out
    assert '[0]: Achievement' in out
    assert 'type_id: int = 1' in out
    assert 'current_variation: Optional[AchievementVariation]' in out
    # HTDatetime values are displayed with their repr
    assert ('event_date: datetime = '
            '<HTDatetime object - 2021-12-20 05:06:00 CET+0100 (S80, W2, D1)>') in out
    assert '\x1b[' not in out  # no ANSI colors outside a terminal


def test_show_tree_max_depth(mocked_chpp: 'CHPP', capsys):
    achievements = mocked_chpp.xml_achievements(user_id=1728698, version='1.4')

    achievements.show_tree(max_depth=1)

    out = capsys.readouterr().out
    assert 'max_points: int = 740' in out  # root fields are still shown
    assert 'achievements: List[Achievement] (46 items)' in out
    assert '[0]' not in out  # list items are not expanded beyond max_depth
    assert '...' in out


def test_show_tree_uniform_value_color(mocked_chpp: 'CHPP', capsys):
    achievements = mocked_chpp.xml_achievements(user_id=1728698, version='1.4')

    achievements.show_tree(color=True, max_depth=2)

    out = capsys.readouterr().out
    assert '\x1b[' in out
    assert 'Achievements' in out
    # values of any type (int, str, None, ...) all share the same color (green)
    assert '\x1b[32m' in out
    assert '\x1b[31m' not in out  # no per-type colors anymore (e.g. red strings)
