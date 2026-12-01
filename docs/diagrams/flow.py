import sys; sys.path.insert(0, ".")
from svglib import SVG
s = SVG(1920, 1080)
G, O, P, B, A = "#2E8B57", "#D98A00", "#7C3AED", "#2F6FDB", "#475569"
s.text(40, 56, "Mission flow", 32, 800, "#0F172A")
s.text(40, 88, "From picking an area to handing off the probability map (planner app, as built in SITL)", 17, 400, "#475569")

# thermal event lane
s.panel(20, 110, 1560, 160, "EVENT · SIMULATED TIME OF DAY", O, "#FFFBF3", "6 4", "#92400E")
s.box(40, 150, 300, 100, ["Simulated clock", "runs 60x from 12:30; jump buttons", "good thermal 05:30–09:30, 17:00–21:00"], "sim", tsize=16, bsize=13)
s.diamond(520, 200, 125, 62, ["Good thermal", "window opens?"])
s.diamond(805, 200, 130, 64, ["Re-sweep due?", "sweep done, not skipped,", "nothing flying"], bsize=12)
s.box(960, 150, 250, 100, ["Agent prompts", "the re-sweep once per", "window, with a Fly button"], "agent", tsize=16, bsize=13)
s.box(1240, 150, 320, 100, ["Thermal re-sweep", "after your Fly or 'go': same area;", "thermal reading → Bayes update"], "built", tsize=16, bsize=13)
s.edge([(340, 200), (395, 200)])
s.edge([(645, 200), (675, 200)], "yes", lpos=(660, 186), lsize=12)
s.edge([(935, 200), (960, 200)], "yes", lpos=(948, 180), lsize=12)
s.edge([(1210, 200), (1240, 200)])

# row A
CY = 372
s.box(30, CY - 50, 220, 100, ["Pick the area", "on the map, or", "ask the agent"], "gate", rx=24)
s.box(290, CY - 50, 250, 100, ["Agent plans the sweep", "coverage path, flight", "time, battery check"], "agent", tsize=16, bsize=13)
s.box(580, CY - 50, 190, 100, ["You approve", "press Fly, or type", "'go' to the agent"], "gate")
s.box(810, CY - 58, 340, 116, ["Sweep: RGB + thermal", "one flight over the area;", "thermal mounted on the dock if needed;", "each object seen → suspect, p = 0.5"], "built")
s.box(1190, CY - 50, 370, 100, ["Auto-summary", "after every flight the agent reports", "what changed and offers the next stage"], "agent")
s.diamond(1730, CY, 115, 78, ["Next stage?", "skipped stages", "are passed over"])
s.edge([(250, CY), (290, CY)]); s.edge([(540, CY), (580, CY)]); s.edge([(770, CY), (810, CY)]); s.edge([(1150, CY), (1190, CY)])
s.edge([(1560, CY), (1615, CY)])
s.edge([(1400, 250), (1400, CY - 50)], "report", lpos=(1400, 286), lsize=12)

# row B: confirm loop (right to left)
BY = 602
s.diamond(1730, BY, 115, 72, ["Suspects only", "or full path?"])
s.edge([(1730, CY + 78), (1730, BY - 72)], "magnetometer, then GPR", lpos=(1730, 490))
s.box(1340, BY - 50, 190, 100, ["You approve", "press Fly, or", "type 'go'"], "gate")
s.edge([(1615, BY), (1530, BY)], "suspects\nonly", lpos=(1572, BY - 26), lsize=12)
s.box(940, BY - 50, 350, 100, ["Staged tool swap on the dock", "set down the mounted sensor, pick", "up the next (90 s, simulated)"], "dock")
s.edge([(1340, BY), (1290, BY)])
s.box(540, BY - 50, 350, 100, ["Fly a one-battery leg", "low pass over each suspect;", "reading → Bayes update of p"], "built")
s.edge([(940, BY), (890, BY)])
s.diamond(300, BY, 110, 72, ["Suspects left", "to read?"])
s.edge([(540, BY), (410, BY)])
s.box(170, 722, 260, 80, ["Land on the dock", "and charge"], "dock")
s.edge([(300, BY + 72), (300, 722)], "yes", lpos=(322, 697), lsize=12)
s.edge([(430, 762), (715, 762), (715, BY + 50)], "next leg, leftovers re-planned", lpos=(572, 762), lsize=12)
s.edge([(300, BY - 72), (300, 482), (1290, 482), (1290, CY + 50)], "no: all read", lpos=(760, 482), lsize=12)
s.box(1600, 722, 260, 90, ["Full path: estimate only", "km and batteries shown; needs", "area splitting (not built yet)"], "note", tsize=15, bsize=13)
s.edge([(1730, BY + 72), (1730, 722)], "full path", lpos=(1730, 697), lsize=12)

# map handoff
s.edge([(1845, CY), (1895, CY), (1895, 850), (1680, 850), (1680, 875)], "all stages done\nor skipped", lpos=(1888, 520), lsize=12, lanchor="end")
s.box(1480, 875, 400, 120, ["Hand off the probability map", "likely ≥ 0.7 · unclear · unlikely ≤ 0.3", "areas with nothing found are", "never marked 'cleared'"], "end")

# legend + notes
for x, k, t in [(40, "gate", "You"), (150, "agent", "Claude agent"), (330, "built", "Flight"), (460, "dock", "Dock"), (580, "sim", "Simulated"), (730, "dec", "Decision")]:
    s.box(x, 862, 30, 20, [""], k, rx=4); s.text(x + 40, 877, t, 14)
notes = [
    "Skips: the re-sweep, magnetometer and GPR stages each have a Skip button, or ask the agent ('skip GPR').",
    "Charge stops: the drone charges before a flight if the pack is short, and between confirm legs.",
    "A sweep flown inside a good thermal window already counts as the re-sweep.",
    "Simulated today: the tool swap, the thermal / magnetometer / GPR readings, and the time of day.",
    "Full-path confirm runs are estimate-only until a drawn area can be split into one-battery pieces.",
]
for i, n in enumerate(notes):
    s.text(40, 918 + i * 26, "•  " + n, 15, 400, "#334155")
open(sys.argv[1], "w").write(s.render())
