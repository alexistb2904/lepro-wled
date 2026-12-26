from __future__ import annotations

TESTED, EXPECTED, LIMITED, REFUSED = "tested", "expected", "limited", "refused"

STRIPS = {
    "S1": (45, 46, 73, 74, 75),
    "S2": (101, 102, 103),
    "N1": (42, 44, 72),
    "SW1": (104, 105, 106, 107, 108),
    "OE1": (88,),
    "PG1": (63, 109, 110),
    "E1": (68, 69, 70, 96, 97, 98, 99, 100, 115, 116, 117, 118),
    "ZB1": (55,),
    "WL1": (50,),
    "STV1": (47, 111, 112),
}
OTHERS = {
    "O1 lamp": (59,),
    "TB1 or TB2 lamp": (57, 58, 87),
    "T1 ceiling lamp": (41, 64, 94),
    "bulb or spot": (
        34,
        35,
        36,
        37,
        38,
        39,
        40,
        43,
        48,
        49,
        51,
        52,
        53,
        54,
        56,
        60,
        61,
        62,
        65,
        66,
        67,
        76,
        84,
        85,
        89,
        90,
        91,
        92,
        93,
        119,
        120,
        121,
        122,
    ),
}
WIFI_ONLY = 33
PLUGS = (77, 78, 79, 82, 83, 86)
NAMES = {pid: name for table in (STRIPS, OTHERS) for name, pids in table.items() for pid in pids} | dict.fromkeys(PLUGS, "P1 plug") | {45: "S1-5"}


def name_of(pid: int) -> str:
    return NAMES.get(pid) or (f"product {pid}" if pid else "")


def refusal(pid: int, version: int = 2) -> str:
    if version == 1:
        return "This Lepro device speaks an older protocol that is not supported."
    if 0 < pid <= WIFI_ONLY:
        return "This Lepro model only works over Wi-Fi with the Lepro servers. It can't be controlled over Bluetooth."
    return "This Lepro device is a plug, not a light." if pid in PLUGS else ""


def support(pid: int, version: int = 2) -> str:
    if refusal(pid, version):
        return REFUSED
    if pid == 45:
        return TESTED
    return EXPECTED if any(pid in pids for pids in STRIPS.values()) else LIMITED
