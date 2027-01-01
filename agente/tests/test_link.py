"""La conexión con la página de un amigo: qué mensajes acepta, qué aconseja y quién puede hablarle."""

import copy

import pytest
from test_server import run, until

from farol import link as link_module
from farol.link import MAX_PLAYERS, Link, LinkError, clean_origin, read_hand
from farol.pilot import Options
from farol.storage import Rivals

PAGE = "https://poker.example"
HAND = {
    "id": 1,
    "help_shown": True,
    "players": [
        {"name": "Ana", "stack": 200},
        {"name": "Luis", "stack": 200},
        {"name": "Yo", "stack": 180, "cards": ["As", "Kd"]},
    ],
    "hero": 2,
    "button": 2,
    "sb": 1,
    "bb": 2,
    "board": [],
    "actions": [],
}


def hand(**changes):
    return {**copy.deepcopy(HAND), **changes}


@pytest.fixture
def link(brain, tmp_path, monkeypatch):
    monkeypatch.setattr(link_module, "LINK_SLICE", 0.0)
    told, hands = [], []
    link = Link(brain, Rivals(tmp_path / "r.json"), Options(think=0.001), told.append, hands.append)
    link.told, link.hands = told, hands
    return link


def test_advises_on_my_turn(link):
    link.receive(hand())
    while link.tick():
        pass
    state = link.told[-1]
    assert state["phase"] == "consejo" and state["analysis"]["choices"]
    # El usuario siempre sale en el asiento 0, con los demás en el mismo orden.
    seen = state["situation"]["hand"]
    assert [p["name"] for p in seen["players"]] == ["Yo", "Ana", "Luis"] and seen["button"] == 0


def test_the_first_advice_does_not_wait(link):
    """Sale con la primera tanda de simulaciones, y después se afina."""
    link.options.think = 60
    link.receive(hand())
    assert link.tick()
    first = link.told[-1]
    assert first["phase"] == "consejo" and first["busy"] and first["analysis"]["action"]
    assert "provisional" in first["message"].lower()
    link.tick()
    assert link.told[-1]["analysis"]["samples"] > first["analysis"]["samples"]


def test_reviews_what_i_did(link):
    link.receive(hand())
    link.tick()
    link.receive(hand(actions=["f"]))
    link.tick()
    review = link.told[-1]["review"]
    assert review["action"] == "f" and review["analysis"]["choices"]
    # Lo que hagan los demás no borra el comentario; una mano nueva, sí.
    link.receive(hand(actions=["f", "c"]))
    assert link.state["review"] == review
    link.receive(hand(id=2))
    assert link.state["review"] is None


def test_waits_for_the_board_and_counts_the_hand(link):
    flop = ["c", "c", "x"]
    link.receive(hand(actions=flop))
    assert not link.tick() and "centro" in link.told[-1]["message"]
    link.receive(hand(actions=flop, board=["2c", "7d", "Jh"]))
    link.tick()
    assert link.told[-1]["phase"] == "esperando" and link.told[-1]["analysis"]["samples"] > 0
    ended = hand(actions=[*flop, "x", "x", "r10", "f", "f"], board=["2c", "7d", "Jh"], result=4)
    link.receive(ended)
    link.receive(ended)
    assert link.hands == [{"result": 2.0}] and link.state["hands"] == 1


def test_showdown_without_the_other_cards(link):
    board = ["2c", "7d", "Jh", "Qs", "3c"]
    link.receive(hand(actions=["c", "c", *["x"] * 10], board=board, result=-2))
    link.tick()
    assert "terminado" in link.told[-1]["message"] and link.hands == [{"result": -1.0}]
    assert link.told[-1]["situation"]["hand"]["board"] == board


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"help_shown": False}, "todos"),
        ({"id": None}, "id"),
        ({"players": [{**p, "cards": ["2c", "2d"]} for p in HAND["players"]]}, "nunca las de los demás"),
        ({"players": [{"name": "Yo", "stack": 5}]}, "players"),
        ({"hero": 0}, "nunca las de los demás"),
        ({"hero": 7}, "hero"),
        ({"button": "2"}, "button"),
        ({"actions": ["sube"]}, "actions"),
        ({"actions": ["fold"]}, "actions"),
        ({"actions": ["foobar"]}, "actions"),
        ({"actions": ["rNaN"]}, "actions"),
        ({"actions": ["r-1"]}, "actions"),
        ({"actions": ["r0"]}, "actions"),
        ({"actions": ["r1"]}, "no cuadra"),
        ({"bb": None}, "no cuadra"),
        ({"board": ["As", "2c", "3c"]}, "no cuadra"),
        ({"result": "mucho"}, "result"),
        ({"result": float("nan")}, "result"),
        ({"result": float("inf")}, "result"),
    ],
)
def test_explains_what_is_wrong(link, changes, message):
    with pytest.raises(LinkError, match=message):
        link.receive(hand(**changes))
    assert link.tick() is False


def test_structured_link_accepts_ten_players_including_the_hero():
    players = [{"name": f"Jugador {i}", "stack": 200} for i in range(MAX_PLAYERS)]
    players[4]["cards"] = ["As", "Kd"]
    message = read_hand(hand(players=players, hero=4, button=0))
    assert len(message["players"]) == MAX_PLAYERS
    assert message["players"][0]["name"] == "Jugador 4"


def test_structured_link_rejects_more_than_the_engine_limit():
    players = [{"name": f"Jugador {i}", "stack": 200} for i in range(MAX_PLAYERS + 1)]
    players[4]["cards"] = ["As", "Kd"]
    with pytest.raises(LinkError, match="2 a 10 jugadores"):
        read_hand(hand(players=players, hero=4, button=0))


def test_accepts_a_well_formed_raise(link):
    link.receive(hand(actions=["r40"]))
    assert link._hand["actions"] == ["r40"]


def test_page_address():
    assert clean_origin("poker.example/mesa/3?x=1") == PAGE
    assert clean_origin("https://Poker.example:443/") == PAGE
    assert clean_origin("http://mesa.local") == "http://mesa.local"
    assert clean_origin("http://192.168.1.20:3000/") == "http://192.168.1.20:3000"
    for bad in ("", None, 3, "file:///c:/mesa.html", "javascript:alert(1)", "https://", "http://a:b"):
        assert clean_origin(bad) is None, bad


def test_only_the_chosen_page_gets_in(brain, tmp_path):
    async def scenario(http, service, port):
        origin = {"Origin": PAGE}
        async with http.post("/api/mesa", json=HAND, headers=origin) as r:
            assert r.status == 403
        ws = await http.ws_connect("/api/ws")
        await ws.send_json({"do": "empezar"})
        assert "dirección" in (await until(ws, lambda m: m["type"] == "error"))["message"]
        await ws.send_json({"do": "ajustes", "settings": {"source": {"kind": "conexion", "page": f"{PAGE}/mesa/4"}}})
        await until(ws, lambda m: m["type"] == "estado" and m["settings"]["source"]["page"] == PAGE)

        async with http.options("/api/mesa", headers=origin) as r:
            assert r.status == 204 and r.headers["Access-Control-Allow-Origin"] == PAGE
        async with http.post("/api/mesa", json=HAND, headers=origin) as r:
            assert r.status == 422 and "Ya estoy sentado" in (await r.json())["error"]
        await ws.send_json({"do": "empezar"})
        await until(ws, lambda m: m["type"] == "estado" and m["running"])

        for headers in ({}, {"Origin": "https://otra.example"}, {**origin, "Host": f"malo.example:{port}"}):
            async with http.post("/api/mesa", json=HAND, headers=headers) as r:
                assert r.status == 403, headers
        # La página elegida solo puede contar la mano: el resto sigue cerrado para ella.
        async with http.get("/api/estado", headers=origin) as r:
            assert r.status == 403
        async with http.post("/api/mesa", data="{", headers=origin) as r:
            assert r.status == 400
        async with http.post("/api/mesa", json=HAND, headers=origin) as r:
            assert await r.json() == {"ok": True}
        advice = await until(ws, lambda m: m["type"] == "piloto" and m["pilot"]["phase"] == "consejo")
        assert advice["pilot"]["analysis"]["choices"]

    run(tmp_path, scenario, _brain=brain)
