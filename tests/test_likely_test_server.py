import pytest

from dzll_launcher.likely_test_server import is_likely_test_server_name

# Real server names (DZLL server DB, 2026-12-02) unless noted.
TEST_SERVERS = [
    "Forpost-3 PVE TEST",
    "NFOservers.com - Chicago test # 25",
    "TEST_server_VojPaKa",
    "[RU] PROVIN_71 Cherna || TEST ||",
    "Zryachiy's Den #2|NoTrader Vanilla+ Novikostok|Test|PvE ONLY|",
    "Campfire Stories -<Test> / Dynamic PVE progression",
    "TEST:TwistedDesertDogs PVE: gear at OKB754:",
    "MnS_PVE_test_3",
    "DISASTERCORP_TEST_1",
    "CernoTestHive",
    "ADTestUS",
    "ChinkoPVE BetaTest|Events|Missions|BP|Quests",
    "NitradoTest",
    "DulliBadlandsTest",
    "Sunrisetest",
    "bdtest",
    "HOGTEST",
    "GunRunnerZTest2",
    "Blackside Germany Testserver",
    "BVDZTESTSERVER",
    "TESTINGSERVER1",
    "sentinaltestserver",
    "LODZ Testing Server",
    "Blood and Bones Tester",
    "[TESTE] OmegaZ Dev Server",
    "Strefa Testy",
    "PVE BRASIL | TESTE | TESTE",
    "GermanDayZ.gg - Projekt D [Closed Testphase]",
    "DoSS | The Channel | TESTBED",
    "Project FOSSIL | 1PP Blackpool Playtest | Dinosaur Survival",
    "VindictaDayZ | Expansion | DEV-BUILD",
    "HASHIMA.GG - Void (Official) [DEV]",
    "Axios-Legacy-Dev",
    "AncientDayZ_Dev",
    "Krionz Dev Server",
    "survivezdevelopment",
    "ChimEra development",
    "Silvermule Namalsk Development | Private",
    "PirateBay DEVELOPMENT | Chernarus | Private Test Server",
]

NOT_TEST_SERVERS = [
    "SURVIVAL OF THE FITTEST",
    "ZURVIVAL of the FITTEST | NAMALSK HARDCORE #1 |",
    "404 Base Not Found | Deerisle latest exp build",
    "bluegaysthegreatest",
    "Bestest Server",  # user report
    "Contest of Champions",  # illustrative
    "Protesting Survivors",  # illustrative
    "The Devil's Playground [PvE]",
    "The 504th Devils",
    "Devils ToyBox WInter Deerisle PvE/Ai/Terje/Traders",
    "Dust Devilz DeerIsle",
    "[RU/EU] DEVASTION CASUAL| PVP | EVENTS | x10 LOOT |",
    "DEVALIADA | PVE | BOTS | HARDCORE",
    "WASTED - DEVELOPED by Crispounsy",
    "TestifyM",
    "[EU] getFran.dev | Vanilla+ | 1PP | VPP Map",
    "Offgrid AU | 1PP + MODS | Balanced | In Development",
    "RASPAD | NH STALKER PVE [IN DEVELOPMENT]",
    "NBS PVP/NORAID | under development",
    "[FR|PVE/PVP] Libertalia | Charnarus Loot X3 (en dev.)",
    "In Development",
    "DayZ Chernarus Vanilla",
    "",
]


@pytest.mark.parametrize("name", TEST_SERVERS)
def test_test_servers_are_recognised(name):
    assert is_likely_test_server_name(name)


@pytest.mark.parametrize("name", NOT_TEST_SERVERS)
def test_ordinary_names_are_not_test_servers(name):
    assert not is_likely_test_server_name(name)


def test_none_is_not_a_test_server():
    assert not is_likely_test_server_name(None)
