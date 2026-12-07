"""Print the fields of the GraphQL types we care about (schema check)."""
import sys
from grid_client import CENTRAL, SERIES_STATE, gql

Q = """query($n:String!){ __type(name:$n){ name kind fields{ name type{ name kind ofType{ name kind ofType{ name kind ofType{name kind} } } } } } }"""


def tname(t):
    while t and not t.get("name"):
        t = t.get("ofType")
    return t["name"] if t else "?"


def show(endpoint, names):
    for n in names:
        t = gql(endpoint, Q, {"n": n}).get("__type")
        if not t:
            print(f"-- {n}: not found")
            continue
        print(f"-- {n}: " + ", ".join(f"{f['name']}:{tname(f['type'])}" for f in (t["fields"] or [])))


if __name__ == "__main__":
    show(CENTRAL, ["Query", "Series", "Tournament", "TeamParticipant", "Team", "Player"])
    show(SERIES_STATE, ["Query", "SeriesState", "GameState", "DraftAction", "Drafter", "Draftable",
                        "GameTeamState", "GamePlayerState", "GameTeamStateLol", "GamePlayerStateLol",
                        "TeamState", "Character", "MapState"] + sys.argv[1:])
