import pytest

from tgshare.common import protocol as P
from tgshare.common.protocol import ProtocolError

ITEM = {"id": 4711, "path": "Música Indie/Audio/Artista - Tema.mp3", "size": 8597234,
        "kind": "audio", "dur": 221, "key": "tg-d5432112345"}

SAMPLES = [
    P.Login("ana", "secreto", P.PROTOCOL_VERSION, 4000, True),
    P.LoginOk("1.2.3.4"),
    P.LoginErr("taken"),
    P.Status(100, 5),
    P.Search("abcd1234", "artista tema -live"),
    P.SearchIn("abcd1234", "ana", "artista"),
    P.Results("abcd1234", "ana", [ITEM], 2, 0),
    P.ResultsIn("abcd1234", "bob", [ITEM, {**ITEM, "dur": None}], 1, 3),
    P.Browse("t1", "bob"),
    P.BrowseIn("t1", "ana"),
    P.BrowseData("t1", "ana", "eJzLSM3JyQcABiwCFQ=="),
    P.BrowseDataIn("t1", "bob", "eJzLSM3JyQcABiwCFQ=="),
    P.Connect("bob"),
    P.ConnectInfo("tok", "bob", "5.6.7.8", 4000, True),
    P.ConnectIn("tok", "ana", "1.2.3.4", 0),
    P.Reverse("tok"),
    P.ReverseIn("tok", "ana", "1.2.3.4", 4001),
    P.Relay("tok"),
    P.RelayIn("tok", "hub.example", 8766),
    P.Ping(),
    P.Pong(),
    P.Error("rate_limit", "search"),
    P.Pm("beto", "hola"),
    P.PmIn("ana", "hola"),
    P.Join("Música"),
    P.Leave("Música"),
    P.Say("Música", "¿alguien tiene el disco?"),
    P.RoomIn("Música", "ana", "¿alguien tiene el disco?"),
    P.RoomUsers("Música", ["ana", "beto"]),
    P.RoomPresence("Música", "ana", True),
    P.RoomDelta("Música", ["ana", "beto"], ["carla"]),
    P.ListRooms(),
    P.RoomList([{"name": "Música", "users": 2}]),
]
PEER_SAMPLES = [
    P.Hello(1, "ana", "tok"),
    P.Xfer(4711, 0),
    P.Xfer(4711, 1024),
    P.Denied("not_shared"),
    P.Queued(3),
    P.Ready(8597234, "tema.mp3", None),
    P.Ready(8597234, "tema.mp3", "ab" * 32),
]


@pytest.mark.parametrize("msg", SAMPLES, ids=lambda m: type(m).__name__)
def test_hub_roundtrip(msg):
    d = msg.to_dict()
    assert d["t"] == msg.T
    assert P.parse_hub(d) == msg


@pytest.mark.parametrize("msg", PEER_SAMPLES, ids=lambda m: f"{type(m).__name__}-{m.to_dict()}")
def test_peer_roundtrip(msg):
    assert P.parse_peer(msg.to_dict()) == msg


def test_all_hub_messages_are_covered():
    assert {type(m) for m in SAMPLES} == set(P.HUB_MESSAGES.values())


def test_from_is_the_json_name():
    d = P.SearchIn("t", "ana", "q").to_dict()
    assert d["from"] == "ana" and "from_" not in d


def test_relay_hello_has_no_t():
    d = P.RelayHello("tok", "D").to_dict()
    assert d == {"tok": "tok", "role": "D"}
    assert P.RelayHello.from_dict(d) == P.RelayHello("tok", "D")
    with pytest.raises(ProtocolError):
        P.RelayHello.from_dict({"tok": "tok", "role": "X"})


def test_optional_fields_default_when_missing():
    assert P.Xfer.from_dict({"t": "xfer", "id": 5}).offset == 0
    assert P.Login.from_dict({"t": "login", "user": "a", "pw": "b", "ver": 1, "port": 0}).register is False
    assert P.Error.from_dict({"t": "error", "reason": "x"}).ref_t == ""


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        "login",
        {},
        {"t": 5},
        {"t": "no_existe"},
        {"t": "login", "user": "a", "pw": "b", "ver": 1},                                # falta port
        {"t": "login", "user": "a", "pw": "b", "ver": "1", "port": 0},                   # ver str
        {"t": "login", "user": "a", "pw": "b", "ver": True, "port": 0},                  # bool no es int
        {"t": "login", "user": "a", "pw": "b", "ver": 1, "port": 70000},                 # fuera de rango
        {"t": "login", "user": 7, "pw": "b", "ver": 1, "port": 0},
        {"t": "login_err", "reason": "inventado"},
        {"t": "search", "tok": "t", "q": "x" * 201},
        {"t": "search_in", "tok": "t", "q": "x"},                                        # falta from
        {"t": "results", "tok": "t", "to": "a", "items": "no", "slots": 0, "queue": 0},
        {"t": "results", "tok": "t", "to": "a", "items": [{"id": 1}], "slots": 0, "queue": 0},
        {"t": "results", "tok": "t", "to": "a", "items": [{**ITEM, "kind": "otro"}], "slots": 0, "queue": 0},
        {"t": "results", "tok": "t", "to": "a", "items": [{**ITEM, "size": -1}], "slots": 0, "queue": 0},
        {"t": "results", "tok": "t", "to": "a", "items": [ITEM] * 101, "slots": 0, "queue": 0},
        {"t": "browse_data", "tok": "t", "to": "a", "data": "A" * (P.MAX_BROWSE_DATA + 1)},
        {"t": "connect_info", "tok": "t", "user": "a", "ip": "x", "port": 1, "online": "si"},
    ],
)
def test_invalid_hub_messages(bad):
    with pytest.raises(ProtocolError):
        P.parse_hub(bad)


@pytest.mark.parametrize(
    "bad",
    [
        {"t": "xfer", "id": 1, "offset": -1},
        {"t": "xfer", "id": "1"},
        {"t": "denied", "reason": "porque_si"},
        {"t": "ready", "size": 1, "name": "a", "sha256": 5},
        {"t": "hello", "v": 1, "user": "a"},
        {"t": "login", "user": "a", "pw": "b", "ver": 1, "port": 0},   # mensaje de hub en canal de peer
    ],
)
def test_invalid_peer_messages(bad):
    with pytest.raises(ProtocolError):
        P.parse_peer(bad)


def test_to_dict_validates_too():
    with pytest.raises(ProtocolError):
        P.Login("a", "b", "uno", 0).to_dict()  # type: ignore[arg-type]
    with pytest.raises(ProtocolError):
        P.Denied("x").to_dict()


@pytest.mark.parametrize("d", [
    {"t": "pm", "to": "ana", "text": "   "},
    {"t": "pm", "to": "ana", "text": "x" * 501},
    {"t": "join", "room": ""},
    {"t": "join", "room": " sala"},
    {"t": "join", "room": "x" * 33},
    {"t": "join", "room": "con\nsalto"},
    {"t": "say", "room": "ok", "text": ""},
])
def test_chat_messages_are_validated(d):
    with pytest.raises(P.ProtocolError):
        P.parse_hub(d)
