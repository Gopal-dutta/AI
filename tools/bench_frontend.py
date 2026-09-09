"""
tools/bench_frontend.py -- frontend responsiveness baseline (P0) / comparison (P1+)

Drives a RUNNING Streamlit app over its own websocket protocol and times how
long the server takes to finish rendering after a simulated click. No browser,
no new dependency: `websockets` and the Streamlit protobufs are already in the
venv.

What it measures, per interaction:
  runs       how many full script runs the click caused (2 = the double-rerun
             tax from `st.session_state.page = ...; st.rerun()`)
  wall_ms    click -> app quiescent (all runs finished, no further messages).
             This is click-to-paint minus browser paint.
  bytes      ForwardMsg payload pushed to the browser for that interaction
  deltas     number of element deltas re-sent

Usage (app must already be running):
    venv\\Scripts\\python.exe -m streamlit run frontend/app.py --server.port 8599 --server.headless true
    venv\\Scripts\\python.exe tools\\bench_frontend.py --port 8599 --label P0-baseline

Writes tools/golden/bench_<label>.json so P1 can be compared against P0.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

import websockets
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUIET_S = 0.6          # no message for this long => app is quiescent
HARD_CAP_S = 90.0      # give up on one interaction


class Session:
    def __init__(self, ws):
        self.ws = ws
        self.buttons = {}     # label -> widget id
        self.inputs = {}      # label -> widget id
        self.last_seen = 0.0

    async def drain(self, quiet=QUIET_S, cap=HARD_CAP_S):
        """Read until the app goes quiet. Returns (runs, nbytes, ndeltas)."""
        runs = nbytes = ndeltas = 0
        t0 = time.perf_counter()
        while True:
            # stay patient until at least one script run has finished;
            # only then use the short quiet window to catch st.rerun() re-runs
            budget = quiet if runs else 30.0
            try:
                raw = await asyncio.wait_for(self.ws.recv(), timeout=budget)
            except asyncio.TimeoutError:
                break
            if time.perf_counter() - t0 > cap:
                break
            nbytes += len(raw)
            msg = ForwardMsg()
            msg.ParseFromString(raw)
            which = msg.WhichOneof("type")
            if which == "delta":
                ndeltas += 1
                self._harvest(msg)
            elif which == "script_finished":
                # 0 = FINISHED_SUCCESSFULLY
                if msg.script_finished == 0:
                    runs += 1
        return runs, nbytes, ndeltas

    def _harvest(self, msg):
        d = msg.delta
        if d.WhichOneof("type") != "new_element":
            return
        el = d.new_element
        k = el.WhichOneof("type")
        if k == "button":
            self.buttons[el.button.label] = el.button.id
        elif k == "text_area":
            self.inputs[el.text_area.label] = (el.text_area.id, el.text_area.default)
        elif k == "text_input":
            self.inputs[el.text_input.label] = (el.text_input.id, el.text_input.default)

    async def click(self, widget_id):
        bm = BackMsg()
        bm.rerun_script.widget_states.widgets.add(id=widget_id, trigger_value=True)
        t = time.perf_counter()
        await self.ws.send(bm.SerializeToString())
        runs, nbytes, ndeltas = await self.drain()
        return (time.perf_counter() - t) * 1000, runs, nbytes, ndeltas

    async def type_text(self, widget_id, value):
        bm = BackMsg()
        bm.rerun_script.widget_states.widgets.add(id=widget_id, string_value=value)
        t = time.perf_counter()
        await self.ws.send(bm.SerializeToString())
        runs, nbytes, ndeltas = await self.drain()
        return (time.perf_counter() - t) * 1000, runs, nbytes, ndeltas


def _find(d, *needles):
    for label, v in d.items():
        low = label.lower()
        if all(n.lower() in low for n in needles):
            return label, v
    return None, None


async def run(port, label, repeats):
    url = f"ws://127.0.0.1:{port}/_stcore/stream"
    results = {}

    async with websockets.connect(
            url, max_size=None, open_timeout=30,
            subprotocols=["streamlit", "PLACEHOLDER_AUTH_TOKEN"],  # type: ignore[arg-type]
    ) as ws:
        s = Session(ws)

        # Streamlit 1.5x does not auto-start the script on connect: the client
        # kicks the first run with an empty rerun_script BackMsg.
        boot = BackMsg()
        boot.rerun_script.SetInParent()
        t = time.perf_counter()
        await ws.send(boot.SerializeToString())
        runs, nbytes, ndeltas = await s.drain()
        cold = (time.perf_counter() - t) * 1000
        results["initial_load"] = {"wall_ms": round(cold, 1), "runs": runs,
                                   "bytes": nbytes, "deltas": ndeltas}
        print(f"initial load          {cold:8.0f} ms   runs={runs}  "
              f"{nbytes:,} B  {ndeltas} deltas")

        lbl_rb, id_rb = _find(s.buttons, "report builder")
        lbl_ch, id_ch = _find(s.buttons, "chat")
        if not id_rb or not id_ch:
            print("!! nav buttons not found; labels seen:",
                  list(s.buttons)[:12])
            return results

        for name, wid in (("chat -> report builder", id_rb),
                          ("report builder -> chat", id_ch)):
            samples = []
            for _ in range(repeats):
                ms, runs, nb, nd = await s.click(wid)
                samples.append((ms, runs, nb, nd))
                # bounce back so the next sample starts from the same place
                other = id_ch if wid == id_rb else id_rb
                await s.click(other)
            med = statistics.median([x[0] for x in samples])
            results[name] = {
                "median_ms": round(med, 1),
                "all_ms": [round(x[0], 1) for x in samples],
                "runs": samples[0][1],
                "bytes": samples[0][2],
                "deltas": samples[0][3],
            }
            print(f"{name:22s}{med:8.0f} ms   runs={samples[0][1]}  "
                  f"{samples[0][2]:,} B  {samples[0][3]} deltas")

        # land on the report builder and try one field edit
        await s.click(id_rb)
        s.inputs.clear()
        await s.drain(quiet=0.4)
        if s.inputs:
            lbl, (wid, cur) = next(iter(s.inputs.items()))
            ms, runs, nb, nd = await s.type_text(wid, (cur or "") + " x")
            results["edit_one_field"] = {"field": lbl[:40], "wall_ms": round(ms, 1),
                                         "runs": runs, "bytes": nb, "deltas": nd}
            print(f"{'edit one field':22s}{ms:8.0f} ms   runs={runs}  "
                  f"{nb:,} B  {nd} deltas   [{lbl[:32]}]")
        else:
            results["edit_one_field"] = {"note": "no editable field on this screen "
                                                 "(report builder needs a case + docs)"}
            print("edit one field         n/a  (report builder gated: needs docs indexed)")

    out = os.path.join(ROOT, "tools", "golden", f"bench_{label}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"\nwrote {os.path.relpath(out, ROOT)}")
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8599)
    ap.add_argument("--label", default="baseline")
    ap.add_argument("--repeats", type=int, default=5)
    a = ap.parse_args()
    asyncio.run(run(a.port, a.label, a.repeats))
