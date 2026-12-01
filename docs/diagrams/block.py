import sys; sys.path.insert(0, ".")
from svglib import SVG
s = SVG(1920, 1080)
G, O, P, B, A = "#2E8B57", "#D98A00", "#7C3AED", "#2F6FDB", "#475569"
s.text(40, 56, "Software system block diagram", 32, 800, "#0F172A")
s.text(40, 88, "Mission planner web app, its simulation stand-ins, and the integration path to the real drone", 17, 400, "#475569")
# legend
for x, y, k, t in [(1100, 34, "built", "Planner software, working in SITL"), (1470, 34, "sim", "Simulation stand-in"), (1700, 34, "agent", "Claude agent"),
                   (1100, 70, "hw", "Drone hardware path, being built")]:
    s.box(x, y, 34, 22, [""], k, rx=5); s.text(x + 44, y + 16, t, 14)
s.add(f'<path d="M1470,81 L1504,81" stroke="{G}" stroke-width="2.4" stroke-dasharray="7 5"/>'); s.text(1514, 86, "Planned link, not flown yet", 14)

# web app
s.pill(40, 168, 130, 54, ["Operator"])
s.panel(200, 118, 1300, 152, "WEB APP · BROWSER (Vite + TypeScript)", B, "#F5F8FE")
ui = [["Map + 3D view", "pick the survey area;", "suspects colored by probability"],
      ["Plan panel", "stages, tool rack, sim clock,", "Fly and Skip buttons"],
      ["Agent chat", "ask in plain words;", "type 'go' to fly an offered plan"],
      ["Flight dashboard", "live telemetry, HUD,", "battery and vitals"]]
for i, l in enumerate(ui):
    s.box(220 + 315 * i, 152, 300, 100, l, "built")
s.edge([(170, 195), (200, 195)])
s.box(1576, 152, 284, 100, ["Anthropic API", "Claude model,", "called over HTTPS"], "agent")

# backend
s.panel(200, 310, 1680, 412, "PLANNER BACKEND · GROUND PC (Python, FastAPI)", B, "#F5F8FE")
s.box(220, 348, 300, 100, ["REST API + WebSocket", "/api/* commands,", "/ws/telemetry stream"], "built")
s.box(556, 343, 984, 104, ["Claude agent · tool-use loop",
      "tools: select_area · plan_scan · preview_path · plan_confirm · start_flight · skip_stage · get_tasks",
      "reports every flight and offers the next stage; flies an offered plan only on your 'go'"], "agent")
s.edge([(370, 270), (370, 348)], "HTTP JSON +\nlive telemetry", A, both=True, lpos=(370, 300))
s.edge([(520, 398), (556, 398)])
s.edge([(1540, 398), (1718, 398), (1718, 252)], "HTTPS", P, both=True, lpos=(1718, 320))
# bus
s.add(f'<path d="M370,448 L370,470 M1048,447 L1048,470 M368,470 L1712,470" stroke="{A}" stroke-width="2" fill="none"/>')
s.text(1066, 463, "tool calls and button presses", 13, 400, "#475569")
row = [["Coverage planner", "area selection on a grid,", "sweep path + flight estimate"],
       ["Survey stages", "sweep · thermal re-sweep ·", "magnetometer · GPR · map"],
       ["Task queue", "suspects, attempts,", "probability per suspect"],
       ["Sensor rack + fusion", "staged tool swap on the dock,", "Bayes update per reading"],
       ["Energy + charge planner", "one-battery legs,", "charge stops on the dock"]]
for i, l in enumerate(row):
    x = 220 + 336 * i
    s.box(x, 490, 296, 100, l, "built")
    s.edge([(x + 148, 470), (x + 148, 490)])
s.hexa(220, 625, 296, 80, ["VehicleLink", "one interface: sim or drone"])
s.box(556, 625, 296, 80, ["MAVLink driver (pymavlink)", "mission upload, arm, AUTO, telemetry"], "built", tsize=16, bsize=13)
s.edge([(368, 590), (368, 625)], "sweep", lpos=(410, 607), lanchor="start")
s.edge([(1040, 590), (1040, 607), (470, 607), (470, 625)], "confirm legs", lpos=(720, 607))
s.edge([(516, 665), (556, 665)])
s.text(1250, 645, "Every flight needs your approval: the Fly button, or 'go' typed to the agent.", 14, 600, "#1F2937")
s.text(1250, 668, "The agent can fly only a plan it offered, on your own message (off: AGENT_CAN_FLY=0).", 14, 400, "#374151")
s.text(1250, 691, "Abort any time; ArduPilot failsafes and the safety pilot never depend on the app.", 14, 400, "#374151")

# sim panel
s.panel(40, 760, 820, 292, "SIMULATION STAND-INS · WORKING TODAY", O, "#FFFBF3", "6 4", "#92400E")
sims = [["Built-in sim", "fast flight model", "for quick runs"],
        ["ArduPilot SITL", "the real autopilot code,", "simulated drone (Docker)"],
        ["Simulated detections", "hidden mines + clutter,", "found under the camera"],
        ["Simulated readings", "thermal · magnetometer · GPR,", "hit rate per object class"],
        ["Simulated clock", "time of day at 60x,", "dawn / dusk thermal windows"],
        ["Simulated dock", "charger model +", "90 s tool swap timer"]]
for i, l in enumerate(sims):
    s.box(60 + 265 * (i % 3), 800 + 128 * (i // 3), 250, 100, l, "sim", tsize=16, bsize=13)
s.edge([(260, 705), (260, 800)], "selects", lpos=(260, 752))
s.edge([(640, 705), (640, 740), (450, 740), (450, 800)], "MAVLink TCP 5760", both=True, lpos=(545, 740))
s.text(60, 1044, "Detections, readings, clock and dock stand in for the real detector, sensors, sun and dock hardware.", 13, 400, "#92400E", italic=True)

# real drone panel
s.panel(900, 760, 980, 292, "REAL DRONE PATH · HARDWARE BEING BUILT, NOT YET FLOWN BY THE APP", G, "#F4FBF6", "6 4", "#14532D")
s.text(920, 800, "On the ground PC", 13, 700, "#14532D")
s.text(1250, 800, "On the drone (10-inch quad)", 13, 700, "#14532D")
s.box(920, 810, 240, 66, ["wfb-ng VRX", "USB Wi-Fi adapter on the PC"], "hw", tsize=16, bsize=13)
s.box(920, 890, 240, 66, ["RGB object detector", "runs on the video downlink"], "hw", tsize=16, bsize=13)
s.box(920, 972, 240, 62, ["ELRS 2.4 GHz transmitter", "safety pilot override"], "hw", tsize=16, bsize=13)
s.box(1250, 810, 180, 92, ["Wyvern Link VTX", "OpenIPC, with the", "downward RGB camera"], "hw", tsize=16, bsize=13)
s.box(1490, 810, 170, 92, ["H743 V2 FC", "ArduPilot Copter"], "hw", tsize=16, bsize=13)
s.box(1720, 810, 145, 92, ["Wio Lite AI", "module interface", "MCU on the sensor"], "hw", tsize=16, bsize=13)
s.box(1712, 950, 160, 84, ["Swappable sensor", "thermal, magnetometer", "or GPR"], "hw", tsize=15, bsize=13)
s.box(1490, 972, 170, 62, ["ELRS receiver"], "hw", tsize=16, bsize=13)
s.edge([(852, 680), (874, 680), (874, 843), (920, 843)], "MAVLink UDP\n(same driver)", G, "7 5", both=True, lpos=(874, 734), lsize=12)
s.edge([(1160, 843), (1250, 843)], "5.8 GHz\nwfb-ng", G, both=True, lpos=(1205, 870), lsize=12)
s.edge([(1040, 876), (1040, 890)], None, G)
s.edge([(920, 930), (893, 930), (893, 738), (1150, 738), (1150, 590)], "suspects", G, "7 5", lpos=(1150, 660), lsize=12)
s.edge([(1430, 856), (1490, 856)], "UART7", G, both=True, lpos=(1460, 836), lsize=12)
s.edge([(1660, 856), (1720, 856)], "UART4", G, both=True, lpos=(1690, 836), lsize=12)
s.edge([(1792, 902), (1792, 950)], "SPI / I2C", G, both=True, lpos=(1792, 926), lsize=12)
s.edge([(1160, 1003), (1490, 1003)], "2.4 GHz CRSF (independent of the app)", G, lpos=(1325, 1003), lsize=12)
s.edge([(1575, 972), (1575, 902)], "UART1", G, lpos=(1575, 937), lsize=12)
s.text(1250, 930, "Video rides 5.8 GHz to the PC;", 12, 400, "#14532D", italic=True)
s.text(1250, 947, "sensor readings ride MAVLink.", 12, 400, "#14532D", italic=True)
open(sys.argv[1], "w").write(s.render())
