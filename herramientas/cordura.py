"""Situaciones de manual: ¿decide Farol lo que diría cualquier buen jugador?"""
import sys, time
sys.path.insert(0, '/home/user/POKER/agente')
from pathlib import Path
from farol.brain import Brain
b = Brain(plan=Path(sys.argv[1])) if len(sys.argv) > 1 else Brain()
def hand(hero, n, cards, acts, board=(), stack=100, bb=1, button=0):
    return {"players": [{"name": f"J{i}", "stack": stack, **({"cards": cards} if i == hero else {})} for i in range(n)], "button": button, "sb": .5, "bb": 1, "hero": hero, "board": list(board), "actions": acts}
# asientos con botón 0: 0 BTN, 1 SB, 2 BB, 3 UTG, 4 MP, 5 CO
C = [
 ("AKs UTG", hand(3, 6, ["As", "Ks"], []), "subir"),
 ("AKo MP tras fold", hand(4, 6, ["As", "Kd"], ["f"]), "subir"),
 ("AA UTG", hand(3, 6, ["As", "Ad"], []), "subir"),
 ("72o UTG", hand(3, 6, ["7s", "2d"], []), "tirar"),
 ("KK vs subida", hand(0, 6, ["Ks", "Kd"], ["f", "r3", "f"]), "resubir"),
 ("AA vs 3bet", hand(3, 6, ["As", "Ad"], ["r3", "f", "f", "r10", "f", "f"]), "resubir"),
 ("KTo CO", hand(5, 6, ["Ks", "Td"], ["f", "f"]), "subir"),
 ("22 BTN tras 2 pagan", hand(0, 6, ["2s", "2d"], ["f", "c", "c"]), "pagar"),
 ("AKs flop K72 4 jug", hand(0, 6, ["As", "Ks"], ["f", "c", "c", "r5", "f", "c", "c", "c", "x", "x", "x"], ["Kh", "7d", "2c"]), "apostar"),
 ("set flop seco", hand(0, 6, ["7s", "7c"], ["f", "f", "f", "r3", "f", "c", "x"], ["Kh", "7d", "2c"]), "apostar"),
 ("nada en river vs bote", hand(0, 6, ["5s", "4s"], ["f", "f", "f", "r3", "f", "c", "x", "x", "x", "x", "r6"], ["Kh", "Qd", "2c", "9h", "8c"]), "tirar"),
 ("color nuts river", hand(0, 6, ["As", "5s"], ["f", "f", "f", "r3", "f", "c", "x", "x", "x", "x", "r6"], ["Ks", "Qs", "2c", "9h", "8s"]), "subir"),
 ("proyecto color flop", hand(0, 6, ["As", "5s"], ["f", "f", "f", "r3", "f", "c", "r3"], ["Ks", "Qs", "2c"]), "pagar/subir"),
 ("top par vs all-in river", hand(0, 6, ["As", "Kd"], ["f", "f", "f", "r3", "f", "c", "x", "r4", "c", "x", "r9", "c", "r84"], ["Kh", "Jd", "Tc", "9h", "8c"]), "tirar"),
 ("HU BTN A5o", hand(0, 2, ["As", "5d"], []), "subir"),
 ("HU BB 10bb vs all-in A9", {**hand(1, 2, ["As", "9d"], ["r10"], stack=10)}, "pagar"),
 ("BTN 10bb A9o", hand(0, 6, ["As", "9d"], ["f", "f", "f"], stack=10), "all-in"),
 ("BB gratis 72o", hand(2, 6, ["7s", "2d"], ["f", "f", "f", "f", "c"]), "pasar"),
]
t = time.time()
for name, h, want in C:
    d = b.think(h, 20000)
    print(f"{name:<26} quiero {want:<12} hace {d['label']:<18} eq {d['equity']:.2f} |", "  ".join(f"{c['label']} {c['ev_bb']:+.2f}±{2*c['error_bb']:.2f} ({c['book']:.2f})" for c in d["choices"]))
print(round(time.time() - t, 1), "s")
