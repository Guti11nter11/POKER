"""Calibración automática: Farol aprende la mesa de las lecturas buenas y la persona da el visto bueno."""

import json

import pytest
from drawn_table import DrawnTable, standard_table

from farol.calibration import Calibrator
from farol.service import Service, _WithProfile
from farol.vision.profile import VERSION, Profile, SeatRegions, away_region


def _read(table, profile=None):
    return table.reader().interpret(table.img, profile)


def test_legacy_profiles_watch_the_area_above_each_name_for_departure():
    name = (0.30, 0.40, 0.12, 0.04)
    profile = Profile(seats=[SeatRegions(name=name)])
    state = away_region(name)
    assert state is not None
    assert ("estado", state) in profile.watched()
    # La región derivada se calcula también para perfiles antiguos que no guardaban «away».
    loaded = Profile.from_dict({"confirmed": True, "version": 2, "seats": [{"name": list(name)}]})
    assert ("estado", state) in loaded.watched()


def test_learns_the_table_from_a_good_reading():
    table = standard_table()
    calibrator = Calibrator()
    assert not calibrator.ready and calibrator.state(Profile())["reads"] == 0
    assert calibrator.offer(table.img, _read(table))
    assert calibrator.ready, calibrator.draft.missing()
    proposal = calibrator.proposal()
    assert proposal.confirmed and len(proposal.seats) == 3
    assert calibrator.picture_with_boxes()[:2] == b"\xff\xd8"  # un JPEG


def test_a_doubtful_reading_teaches_nothing():
    table = standard_table()
    view = _read(table)
    view.confidence = 0.5
    calibrator = Calibrator()
    assert not calibrator.offer(table.img, view)
    assert calibrator.reads == 0 and calibrator.proposal() is None


def test_missing_says_what_is_left():
    assert Profile().missing()[:2] == ["tus dos cartas", "las cartas de la mesa (hace falta ver el flop)"]
    table = standard_table()
    full = Profile.from_view(_read(table), table.image.size, table.img)
    assert full.missing() == []
    full.seats[1].stack = None
    assert full.missing() == ["el nombre o las fichas del rival 2"]


def test_later_readings_fill_the_gaps():
    table = standard_table()
    full = Profile.from_view(_read(table), table.image.size, table.img)
    partial = Profile.from_view(_read(table), table.image.size)
    partial.board, partial.pot = [], None
    partial.seats[0].bet = None
    partial.merge(full)
    assert partial.board == full.board and partial.pot == full.pot
    assert partial.seats[0].bet == full.seats[0].bet


def test_ignore_zones_survive_the_disk(tmp_path):
    profile = Profile(pot=(0.4, 0.4, 0.2, 0.1), ignore=[(0.1, 0.5, 0.1, 0.01)], confirmed=True)
    profile.save(tmp_path / "mesa.json")
    again = Profile.load(tmp_path / "mesa.json")
    assert again == profile and again.version == VERSION
    assert ("ignorar", (0.1, 0.5, 0.1, 0.01)) in again.watched()


def test_old_profiles_are_kept(tmp_path):
    """Un mesa.json de la versión 1 (sin versión ni confirmación) conserva todo y se sigue usando."""
    old = {
        "pot": [0.4, 0.4, 0.2, 0.1],
        "buttons": {"fold": [0.1, 0.8, 0.1, 0.05]},
        "seats": [{"name": [0, 0, 0.1, 0.05]}],
    }
    (tmp_path / "mesa.json").write_text(json.dumps(old), "utf-8")
    profile = Profile.load(tmp_path / "mesa.json")
    assert profile.confirmed and profile.version == VERSION and profile.ignore == []
    assert profile.pot == (0.4, 0.4, 0.2, 0.1) and profile.seats[0].name == (0, 0, 0.1, 0.05)


def test_service_confirms_saves_and_reloads(tmp_path):
    service = Service(folder=tmp_path)
    with pytest.raises(Exception, match="Falta"):
        service.confirm_calibration()
    table = standard_table()
    reader = _WithProfile(table.reader(), service)
    reader.interpret(table.img)
    assert service.status()["calibration"]["ready"]
    service.confirm_calibration()
    assert service.profile.confirmed and reader.profile is service.profile
    again = Service(folder=tmp_path)
    assert again.profile == service.profile and again.status()["calibration"]["confirmed"]
    again.recalibrate()
    assert not again.profile.confirmed and not (tmp_path / "mesa.json").exists()
    # La mesa de antes no se pierde: queda una copia por si la nueva sale peor.
    assert Profile.load(tmp_path / "mesa.anterior.json") == service.profile
    assert again.status()["calibration"]["previous"]
    # «Volver a la mesa anterior» la recupera ya confirmada, y se puede deshacer.
    again.restore_profile()
    assert again.profile == service.profile and again.profile.confirmed
    assert (tmp_path / "mesa.json").exists()
    again.forget("mesa")
    assert not (tmp_path / "mesa.json").exists() and (tmp_path / "mesa.anterior.json").exists()


def test_restoring_without_a_previous_table_says_so(tmp_path):
    with pytest.raises(Exception, match="anterior"):
        Service(folder=tmp_path).restore_profile()


def test_only_a_confirmed_profile_is_used(tmp_path):
    service = Service(folder=tmp_path)
    table = standard_table()
    service.profile = Profile.from_view(_read(table), table.image.size, table.img)
    assert _WithProfile(table.reader(), service).profile is None
    service.profile.confirmed = True
    assert _WithProfile(table.reader(), service).profile is service.profile


def test_a_seat_never_seen_whole_does_not_block_forever(monkeypatch):
    import farol.calibration as calibration

    table = standard_table()
    view = _read(table)
    view.seats[2].name = view.seats[2].stack = None  # un rival tapado: nunca se ve entero
    view.seats[2].regions.pop("name", None)
    view.seats[2].regions.pop("stack", None)
    monkeypatch.setattr(calibration, "PATIENCE", 3)
    calibrator = Calibrator()
    calibrator.offer(table.img, view)
    assert not calibrator.ready and "el nombre o las fichas del rival 3" in calibrator.draft.missing()
    calibrator.offer(table.img, view)
    calibrator.offer(table.img, view)
    assert calibrator.ready
    proposal = calibrator.proposal()
    assert len(proposal.seats) == 2 and not proposal.missing(every_seat=False)


def test_tidy_removes_invented_rivals():
    from farol.vision.profile import SeatRegions

    profile = Profile(
        seats=[
            SeatRegions(name=(0.1, 0.1, 0.1, 0.03), stack=(0.1, 0.13, 0.1, 0.03)),
            SeatRegions(stack=(0.5, 0.13, 0.1, 0.03)),  # sin nombre: «Rival 3»
            SeatRegions(name=(0.11, 0.1, 0.1, 0.03), stack=(0.11, 0.13, 0.1, 0.03)),  # el mismo sitio otra vez
            SeatRegions(name=(0.8, 0.1, 0.1, 0.03), stack=(0.8, 0.13, 0.1, 0.03)),
        ]
    )
    assert profile.tidy() and [s.name[0] for s in profile.seats] == [0.1, 0.8]
    assert not profile.tidy()


def test_a_newcomer_is_added_to_the_profile(tmp_path):
    service = Service(folder=tmp_path)
    table = standard_table()
    service.profile = Profile.from_view(_read(table), table.image.size, table.img)
    service.profile.confirmed = True
    before = len(service.profile.seats)
    service.improve_profile({"newseat.0.name": (0.45, 0.02, 0.1, 0.03), "newseat.0.stack": (0.45, 0.05, 0.1, 0.03)})
    assert len(service.profile.seats) == before + 1
    assert Profile.load(tmp_path / "mesa.json").seats[-1].name == (0.45, 0.02, 0.1, 0.03)


def test_the_table_is_saved_by_itself_once_settled(tmp_path, monkeypatch):
    import farol.calibration as calibration

    monkeypatch.setattr(calibration, "SETTLE", 2)
    service = Service(folder=tmp_path)
    table = standard_table()
    view = _read(table)
    service._learn(table.img, view)
    assert not service.profile.confirmed
    service._learn(table.img, view)
    service._learn(table.img, view)
    assert service.profile.confirmed and (tmp_path / "mesa.json").exists()


def _other_table():
    """Otra mesa del torneo: la misma app, pero los rivales están en otros sitios."""
    t = DrawnTable()
    for i, code in enumerate(("Ah", "7d", "2c")):
        t.card(code, 440 + 72 * i, 330)
    t.card("Ks", 580, 560)
    t.card("Kd", 645, 560)
    t.text("Yo", 640, 665, 18)
    t.text("1.960", 640, 688, 18)
    t.player("Pepe", "3.100", 330, 150, bet="40")
    t.player("Rosa", "1.500", 950, 150)
    t.player("Teo", "2.250", 1130, 560)
    t.text("Bote: 160", 640, 290)
    t.text("Ciegas 10/20", 90, 20, 16)
    t.button("Retirarse", 760, 750, (150, 40, 40))
    t.button("Igualar 40", 930, 750, (40, 120, 60))
    t.button("Subir a 80", 1100, 750, (190, 130, 30))
    return t


def test_a_learned_table_that_no_longer_fits_is_learned_again(tmp_path):
    """Seguro: en otra mesa del torneo, la mesa aprendida leía un rival de seis y tomaba el bote por tu apuesta.
    Una vez por mano se compara con la pantalla entera; si no casa, se guarda como anterior y se aprende otra vez."""
    service = Service(folder=tmp_path)
    table = standard_table()
    reader = _WithProfile(table.reader(), service)
    reader.interpret(table.img)
    service.confirm_calibration()
    said = []
    service.notify = said.append
    # En la misma mesa sigue valiendo.
    reader.interpret(table.img)
    assert service.profile.confirmed
    # En otra mesa, no: se lee la pantalla entera, se avisa y se vuelve a aprender.
    other = _other_table()
    reader._reader = other.reader()
    reader._checked = None
    view = reader.interpret(other.img)
    assert sorted(s.name for s in view.seats) == ["Pepe", "Rosa", "Teo"]
    assert not service.profile.confirmed
    assert (tmp_path / "mesa.anterior.json").exists()
    assert any(m.get("type") == "error" and "ha cambiado" in m["message"] for m in said)
