"""Tests of the chase-mcp tools, through an MCP client."""

import asyncio
import json
import os
import sys

import pytest
from chase_cps.backends import ADAPTERS
from mcp import Client, StdioServerParameters

from chase_mcp.server import server

pytestmark = pytest.mark.skipif(
    not (ADAPTERS["nuxmv"].available() or ADAPTERS["nusmv"].available()),
    reason="nuXmv/NuSMV not installed")

SPEC = {"name": "Spec", "inputs": {"req": "bool"}, "outputs": {"grant": "bool"},
        "assumptions": ["G F !req"], "guarantees": ["G (req -> F grant)"]}
IMPL = {"name": "Impl", "inputs": {"req": "bool"}, "outputs": {"grant": "bool"},
        "guarantees": ["G (req -> X grant)"]}


def call(name, arguments, target=server):
    async def run():
        async with Client(target) as client:
            result = await client.call_tool(name, arguments)
            text = result.content[0].text
            if result.is_error:
                return True, text
            try:
                return False, json.loads(text)
            except json.JSONDecodeError:
                return False, text
    return asyncio.run(run())


def test_tools_are_listed():
    async def run():
        async with Client(server) as client:
            return {t.name for t in (await client.list_tools()).tools}
    assert {"compose", "conjoin", "disjoin", "merge", "divide", "separate", "saturate",
            "simplify", "refines", "verify", "is_consistent", "is_compatible",
            "is_realizable", "synthesize", "implies", "is_satisfiable", "is_implementation",
            "is_environment", "remove_redundant", "parse_spec", "to_spec", "parse_sva", "to_sva", "rtl_ports", "imply", "coimply",
            "invert", "assume", "ensure", "unsat_core", "unrealizable_core", "is_well_separated",
            "is_vacuous", "is_receptive", "visualize", "repair",
            "parse_c", "check_c", "parse_smv"} == asyncio.run(run())


def test_refine_valid_and_counterexample():
    err, r = call("refines", {"refined": IMPL, "abstract": SPEC})
    assert not err and r["status"] == "valid"
    err, r = call("refines", {"refined": SPEC, "abstract": IMPL})
    assert not err and r["status"] == "invalid" and r["failed"] == "assumptions"
    assert r["assumptions"]["trace"]["loop"]


def test_compose_then_refine():
    c1 = {"name": "C1", "inputs": {"a": "bool"}, "outputs": {"b": "bool"},
          "assumptions": ["G a"], "guarantees": ["G (a -> b)"]}
    c2 = {"name": "C2", "inputs": {"b": "bool"}, "outputs": {"c": "bool"},
          "assumptions": ["G b"], "guarantees": ["G (b -> c)"]}
    top = {"name": "Top", "inputs": {"a": "bool"}, "outputs": {"c": "bool"},
           "assumptions": ["G a"], "guarantees": ["G c"]}
    err, comp = call("compose", {"contracts": [c1, c2], "name": "Sys"})
    assert not err and comp["name"] == "Sys" and "b" in comp["outputs"]
    err, r = call("refines", {"refined": comp, "abstract": top})
    assert not err and r["status"] == "valid"
    err, terms = call("compose", {"contracts": [c1, c2], "discharge": True})
    assert not err and terms["assumptions"] == ["G a"]
    err, r = call("refines", {"refined": terms, "abstract": top})
    assert not err and r["status"] == "valid"


def test_merge_and_divide_with_discharge():
    grant = {"name": "Grant", "inputs": {"r": "bool"}, "outputs": {"g": "bool"},
             "guarantees": ["G F (g | !r)"]}
    lock = {"name": "Lock", "inputs": {"r": "bool", "l": "bool"}, "outputs": {"g": "bool"},
            "assumptions": ["G (l -> r)"], "guarantees": ["G (l -> g)"]}
    err, m = call("merge", {"contracts": [grant, lock], "discharge": True})
    assert not err and m["assumptions"] == ["G (l -> r)"]
    assert sorted(m["guarantees"]) == ["G (l -> g)", "G F (g | !r)"]
    err, r = call("is_realizable", {"contract": m})
    assert not err and r["status"] == "realizable"
    system = {"name": "Sys", "inputs": {"a": "bool"}, "outputs": {"b": "bool", "c": "bool"},
              "assumptions": ["G a"], "guarantees": ["G c"]}
    part = {"name": "Part", "inputs": {"a": "bool"}, "outputs": {"b": "bool"},
            "assumptions": ["G a"], "guarantees": ["G (a -> b)"]}
    c3 = dict(grant, name="C3", inputs={"r": "bool", "l": "bool"}, assumptions=["G (l -> r)"])
    err, k = call("conjoin", {"contracts": [c3, lock], "discharge": True})
    assert not err and k["assumptions"] == ["G (l -> r)"]
    assert sorted(k["guarantees"]) == ["G (l -> g)", "G F (g | !r)"]
    err, q = call("divide", {"system": system, "part": part, "discharge": True})
    assert not err and sorted(q["assumptions"]) == ["G (a -> b)", "G a"]
    assert q["guarantees"] == ["G c"]


def test_consistency_compatibility_and_implies():
    err, r = call("is_consistent", {"contract": SPEC})
    assert not err and r["status"] == "sat"
    err, r = call("verify", {"contract": SPEC})
    assert not err and r["status"] == "sat" and r["compatible"]["status"] == "sat"
    contradictory = dict(SPEC, assumptions=["G req", "F !req"])
    err, r = call("is_compatible", {"contract": contradictory})
    assert not err and r["status"] == "unsat"
    err, r = call("implies", {"phi": "G (req -> F grant)", "psi": "G (req -> X grant)",
                              "variables": {"req": "bool", "grant": "bool"}})
    assert not err and r["status"] == "invalid" and "trace" in r


def test_errors_are_reported_not_fatal():
    bad = dict(SPEC, guarantees=["G (req -> F"])
    err, text = call("refines", {"refined": bad, "abstract": SPEC})
    assert err and "syntax error" in text
    # The server is still usable after an error.
    err, r = call("is_compatible", {"contract": SPEC})
    assert not err and r["status"] == "sat"


def test_stdio_server():
    params = StdioServerParameters(command=sys.executable, args=["-m", "chase_mcp"],
                                    env=dict(os.environ))
    err, r = call("refines", {"refined": IMPL, "abstract": SPEC}, target=params)
    assert not err and r["status"] == "valid"
    # The CHASE libraries print messages while parsing: they must not reach
    # the standard output, which carries the protocol.
    err, r = call("compose", {"contracts": [SPEC, dict(IMPL, name="Impl2",
                                                       outputs={"ack": "bool"},
                                                       guarantees=["G ack"])]},
                  target=params)
    assert not err and r["name"]


def test_server_version():
    import chase_mcp

    async def run():
        async with Client(server) as client:
            return client.server_info
    info = asyncio.run(run())
    assert info.name == "chase" and info.version == chase_mcp.__version__


def test_context():
    # Finite traces encoded with alive: without the axiom, the words where
    # alive is false from the start satisfy both guarantees.
    c = {"name": "C", "inputs": {"alive": "bool"}, "outputs": {"a": "bool"},
         "guarantees": ["G (alive -> a)", "G (alive -> !a)"]}
    err, r = call("verify", {"contract": c})
    assert not err and r["status"] == "sat"
    err, r = call("verify", {"contract": c, "context": ["alive & (alive U G !alive)"]})
    assert not err and r["status"] == "unsat"
    err, r = call("verify", {"contract": c, "context": ["G x"]})
    assert err and "undeclared variables ['x'] in the context" in r


def test_algebra_bounds():
    err, meet = call("conjoin", {"contracts": [SPEC, IMPL]})
    assert not err
    err, join = call("disjoin", {"contracts": [SPEC, IMPL]})
    assert not err
    for c in (SPEC, IMPL):
        assert call("refines", {"refined": meet, "abstract": c})[1]["status"] == "valid"
        assert call("refines", {"refined": c, "abstract": join})[1]["status"] == "valid"


def test_quotient_with_part_refines_system():
    system = {"name": "Sys", "inputs": {"a": "bool"}, "outputs": {"c": "bool"},
              "assumptions": ["G a"], "guarantees": ["G c"]}
    part = {"name": "Part", "inputs": {"b": "bool"}, "outputs": {"c": "bool"},
            "assumptions": ["G b"], "guarantees": ["G (b -> c)"]}
    err, q = call("divide", {"system": system, "part": part})
    assert not err and "b" in q["outputs"]
    err, comp = call("compose", {"contracts": [part, q]})
    assert not err
    assert call("refines", {"refined": comp, "abstract": system})[1]["status"] == "valid"


def test_implementation_and_environment():
    err, r = call("is_implementation",
                  {"implementation": "G (req -> X grant)", "contract": SPEC})
    assert not err and r["status"] == "valid"
    err, r = call("is_environment", {"contract": SPEC, "environment": "G req"})
    assert not err and r["status"] == "invalid"


BLOCKING = """MODULE main
IVAR
  req : boolean;
VAR
  grant : boolean;
ASSIGN
  init(grant) := FALSE;
TRANS
  next(grant) = req
TRANS
  !(grant & req)
"""
NEXT = {"name": "Next", "inputs": {"req": "bool"}, "outputs": {"grant": "bool"},
        "guarantees": ["G (req -> X grant)"]}


def test_state_machines():
    err, r = call("is_implementation", {"contract": NEXT, "smv": BLOCKING})
    assert not err and r["status"] == "valid"
    err, r = call("is_receptive", {"contract": NEXT, "smv": BLOCKING})
    assert not err and r["status"] == "not_receptive"
    assert r["details"]["input"] == {"req": True}
    machine = {"name": "Slow", "inputs": {"req": "bool"}, "outputs": {"grant": "bool"},
               "states": ["idle", "busy"], "initial": "idle",
               "transitions": [
                   {"from": "idle", "when": "req", "outputs": {"grant": False}, "to": "busy"},
                   {"from": "idle", "when": "!req", "outputs": {"grant": False}, "to": "idle"},
                   {"from": "busy", "outputs": {"grant": True}, "to": "idle"}]}
    err, r = call("is_implementation", {"contract": NEXT, "machine": machine})
    assert not err and r["status"] == "invalid"
    err, r = call("is_receptive", {"contract": NEXT, "machine": machine})
    assert not err and r["status"] == "receptive"
    env = "MODULE main\nVAR\n  req : boolean;\nASSIGN\n  init(req) := FALSE;\n  next(req) := !req;\n"
    spaced = {**NEXT, "name": "Spaced", "assumptions": ["G (req -> X !req)"]}
    err, r = call("is_environment", {"contract": spaced, "smv": env})
    assert not err and r["status"] == "valid"
    err, msg = call("is_implementation", {"contract": NEXT})
    assert err and "formula or as a state machine" in msg
    err, msg = call("is_implementation", {"contract": NEXT, "smv": "MODULE main\nVAR\n  x : boolean;\n"})
    assert err and "does not declare" in msg


slugs = pytest.mark.skipif(not ADAPTERS["slugs"].available(), reason="slugs not installed")


@slugs
def test_controller_and_vacuity():
    arb = {"name": "Arb", "inputs": {"req": "bool"}, "outputs": {"grant": "bool"},
           "assumptions": ["!req", "G ((req & grant) -> X !req)", "G ((req & !grant) -> X req)"],
           "guarantees": ["!grant", "G (grant -> req)", "G F (!req | grant)"]}
    err, r = call("synthesize", {"contract": arb})
    assert not err and r["status"] == "realizable"
    err, q = call("is_implementation", {"contract": arb, "controller": r["controller"]})
    assert not err and q["status"] == "valid"
    err, q = call("is_receptive", {"contract": arb, "controller": r["controller"]})
    assert not err and q["status"] == "receptive"
    free = {**arb, "name": "Free", "assumptions": []}
    err, q = call("is_receptive", {"contract": free, "controller": r["controller"],
                                   "synthesized_from": arb})
    assert not err and q["status"] == "not_receptive"
    err, v = call("is_vacuous", {"contract": arb})
    assert not err and v["status"] == "not_vacuous" and v["checked"] == ["grant"]
    trusting = {**arb, "name": "Trusting", "assumptions": ["!req", "G F !req"]}
    err, v = call("is_vacuous", {"contract": trusting, "core": True})
    assert not err and v["status"] == "vacuous"
    assert v["vacuous"][0]["mode"] == "never" and v["vacuous"][0]["core"]["core"] == ["G F !req"]


def test_spec_round_trip():
    err, text = call("to_spec", {"contracts": [SPEC], "name": "demo"})
    assert not err and "CONTRACT Spec" in text
    err, r = call("parse_spec", {"text": text})
    assert not err and r["contracts"][0]["name"] == "Spec"
    err, msg = call("parse_spec", {"path": "/nonexistent.ltl"})
    assert err and "no such file" in msg



def test_native_output_does_not_reach_protocol():
    import subprocess
    code = ("import os; from chase_mcp.server import _protocol_stdout; "
            "out = _protocol_stdout(); os.write(1, b'INFO: native\\n'); "
            "out.write('protocol\\n'); out.flush()")
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       timeout=60, env=dict(os.environ))
    assert p.stdout == "protocol\n"
    assert "INFO: native" in p.stderr


def test_saturate_simplify_and_remove_redundant():
    err, s = call("saturate", {"contract": SPEC})
    assert not err and s["guarantees"] == ["G F !req -> G (req -> F grant)"]
    redundant = dict(SPEC, assumptions=["G F !req", "F !req"],
                     guarantees=["G (req -> X grant)", "G (req -> F grant)"])
    err, s = call("simplify", {"contract": dict(SPEC, guarantees=["F grant | F req"])})
    assert not err and s["guarantees"] == ["F (grant | req)"]
    err, r = call("remove_redundant", {"contract": redundant})
    assert not err
    assert r["removed_assumptions"] == ["F !req"]
    assert r["removed_guarantees"] == ["G (req -> F grant)"]
    assert r["contract"]["guarantees"] == ["G (req -> X grant)"]


def test_implication_reciprocal_and_actions():
    err, i = call("imply", {"premise": SPEC, "conclusion": IMPL})
    assert not err
    err, meet = call("conjoin", {"contracts": [i, SPEC]})
    assert call("refines", {"refined": meet, "abstract": IMPL})[1]["status"] == "valid"
    err, k = call("coimply", {"first": SPEC, "second": IMPL})
    assert not err and k["name"]
    err, r = call("invert", {"contract": SPEC})
    assert not err and set(r["inputs"]) == {"grant"} and set(r["outputs"]) == {"req"}
    err, a = call("assume", {"contract": SPEC, "formula": "G F grant"})
    assert call("refines", {"refined": SPEC, "abstract": a})[1]["status"] == "valid"
    err, e = call("ensure", {"contract": SPEC, "formula": "G (grant -> X !grant)"})
    assert call("refines", {"refined": e, "abstract": SPEC})[1]["status"] == "valid"
    err, msg = call("assume", {"contract": SPEC, "formula": "G z"})
    assert err and "undeclared" in msg


def test_cores():
    arb = {"name": "Arb", "inputs": {"req": "bool", "stop": "bool"}, "outputs": {"grant": "bool"},
           "assumptions": ["G F req"],
           "guarantees": ["!grant", "G (req -> X grant)", "G (stop -> X !grant)", "G F grant"]}
    if ADAPTERS["slugs"].available():
        err, r = call("unrealizable_core", {"contract": arb})
        assert not err and r["status"] == "found"
        assert r["core"]["guarantees"] == ["G (req -> X grant)", "G (stop -> X !grant)"]
        err, r = call("is_realizable", {"contract": arb, "core": True})
        assert not err and r["core"]["status"] == "found"
    err, r = call("unsat_core", {"formulas": ["p", "G (p -> X p)", "G F q", "F !p"],
                                 "variables": {"p": "bool", "q": "bool"}})
    assert not err and r["core"] == ["p", "G (p -> X p)", "F !p"]
    c = {"name": "C", "inputs": {"a": "bool"}, "outputs": {"b": "bool"},
         "assumptions": ["G a", "F !a"], "guarantees": ["G b"]}
    err, r = call("is_compatible", {"contract": c, "core": True})
    assert not err and r["status"] == "unsat" and r["core"]["core"]["assumptions"] == ["G a", "F !a"]
    err, msg = call("unsat_core", {})
    assert err and "either" in msg


@pytest.mark.skipif(not ADAPTERS["slugs"].available(), reason="slugs not installed")
def test_well_separation():
    c = {"name": "Arb", "inputs": {"req": "bool"}, "outputs": {"grant": "bool"},
         "assumptions": ["G F req", "G (grant -> X !req)"], "guarantees": ["G !grant"]}
    # without the guarantees (Def. 2), granting forever forces the violation
    err, r = call("is_well_separated", {"contract": c, "core": True, "with_guarantees": False})
    assert not err and r["status"] == "not_separated" and "controller" in r
    assert r["core"]["core"]["assumptions"] == ["G F req", "G (grant -> X !req)"]
    # keeping G !grant (the default), the component cannot
    err, r = call("is_well_separated", {"contract": c})
    assert not err and r["status"] == "separated"


def test_remove_redundant_for_synthesis():
    c = {"name": "A", "inputs": {"req": "bool"}, "outputs": {"grant": "bool"},
         "assumptions": ["G F req"], "guarantees": ["G (req -> grant)", "G F grant"]}
    err, r = call("remove_redundant", {"contract": c, "synth": True, "core": True})
    assert not err and r["contract"]["guarantees"] == ["G (req -> grant)"]
    assert r["removed"] == [{"term": "G F grant", "part": "guarantee", "kind": "justice",
                             "core": ["G F req", "G (req -> grant)"]}]
    # the two differ when the assumptions are wrong
    bad = {"name": "Bad", "inputs": {"x": "bool"}, "outputs": {"g": "bool"},
           "assumptions": ["G F (x & !x)"], "guarantees": ["G g", "G !g"]}
    err, r = call("remove_redundant", {"contract": bad})
    # terms in conflict are all kept, and the reason says so
    assert not err and r["contract"]["guarantees"] == ["G g", "G !g"] and "conflict" in r["reason"]
    err, r = call("remove_redundant", {"contract": bad, "synth": True})
    assert not err and r["contract"]["guarantees"] == ["G g", "G !g"]
    err, r = call("remove_redundant", {"contract": c, "synth": True, "context": ["G req"]})
    assert err


def test_words():
    inc = {"name": "Inc", "inputs": {"a": "word[8]"}, "outputs": {"b": "word[8]"},
           "guarantees": ["G (b = a + 1)"]}
    err, r = call("implies", {"phi": "a = 255 & b = a + 1", "psi": "b = 0",
                              "variables": {"a": "word[8]", "b": "word[8]"}})
    assert not err and r["status"] == "valid"
    spec = {"name": "Odd", "inputs": {"a": "word[8]"}, "outputs": {"b": "word[8]"},
            "assumptions": ["G (a[0] = 0)"], "guarantees": ["G (b[0] = 1)"]}
    err, r = call("refines", {"refined": inc, "abstract": spec})
    assert not err and r["status"] == "valid"
    err, r = call("compose", {"contracts": [inc, {"name": "Dbl", "inputs": {"b": "word[8]"},
                                                  "outputs": {"c": "word[8]"},
                                                  "guarantees": ["G (c = b << 1)"]}]})
    assert not err and r["outputs"] == {"b": "word[8]", "c": "word[8]"}
    err, r = call("verify", {"contract": {**inc, "guarantees": ["G (b = a :: a)"]}})
    assert err and "same width" in r
    err, r = call("verify", {"contract": {**inc, "inputs": {"a": "word[x]"}}})
    assert err


def test_sva():
    text = """module m (input logic clk, input logic req, output logic gnt,
                        output logic [7:0] count);
      A0: assume property (@(posedge clk) req |=> !req);
      G0: assert property (@(posedge clk) req |-> ##[1:2] gnt);
      G1: assert property (@(posedge clk) count == $past(count) + 1);
      G2: assert property (@(posedge clk) req |-> ##[1:$] gnt);
    endmodule"""
    err, r = call("parse_sva", {"text": text})
    assert not err, r
    assert r["contract"]["inputs"] == {"req": "bool"}
    assert r["contract"]["outputs"] == {"count": "word[8]", "gnt": "bool"}
    from chase_cps import ltl
    assert [ltl.parse(p["formula"]) for p in r["properties"]][:2] == [
        ltl.parse("G (req -> X !req)"), ltl.parse("G (req -> (X gnt | X X gnt))")]
    assert r["properties"][2]["from_cycle"] == 1
    assert r["skipped"][0]["label"] == "G2" and "s_eventually" in r["skipped"][0]["reason"]
    err, sv = call("to_sva", {"contract": r["contract"], "reset": "!rst_n", "bind": "m"})
    assert not err and "assert property" in sv and "bind m m_sva m_sva_i (.*);" in sv
    err, back = call("parse_sva", {"text": sv})
    assert not err and not back["skipped"]
    err, msg = call("parse_sva", {})
    assert err


BUF1 = """
module buf1 #(parameter W = 4) (input clk, input reset_i, input v_i, input [W-1:0] data_i,
                                output ready_and_o, output v_o, output [W-1:0] data_o,
                                input yumi_i);
  logic full;
  logic [W-1:0] d;
  assign ready_and_o = !full;
  assign v_o = full;
  assign data_o = d;
  always_ff @(posedge clk) begin
    if (reset_i) full <= 1'b0;
    else if (full) full <= !yumi_i;
    else full <= v_i;
    if (v_i && !full) d <= data_i;
  end
endmodule
"""


def test_rtl():
    from chase_cps.rtl import yosys
    if yosys() is None:
        pytest.skip("Yosys not installed")
    rtl = {"top": "buf1", "sources": {"buf1.sv": BUF1}, "reset": "reset_i",
           "names": {"ready_and_o": "ready_o"}}
    err, ports = call("rtl_ports", {"rtl": rtl})
    assert not err, ports
    assert ports["inputs"] == {"v_i": "bool", "data_i": "word[4]", "yumi_i": "bool"}
    assert ports["outputs"] == {"ready_o": "bool", "v_o": "bool", "data_o": "word[4]"}
    assert ports["reset"] == "reset_i" and ports["start"] == 1
    slot = {"name": "Slot", "inputs": ports["inputs"], "outputs": ports["outputs"],
            "assumptions": ["G (yumi_i -> v_o)"],
            "guarantees": ["G (v_o & !yumi_i -> X v_o)", "G (v_o -> !ready_o)"]}
    err, r = call("is_implementation", {"contract": slot, "rtl": rtl})
    assert not err and r["status"] == "valid", r
    err, r = call("is_implementation", {"contract": {**slot, "guarantees": ["G ready_o"]}, "rtl": rtl})
    assert not err and r["status"] == "invalid"
    err, r = call("is_receptive", {"contract": slot, "rtl": rtl})
    assert not err and r["status"] == "receptive"
    err, msg = call("is_implementation", {"contract": slot, "rtl": {"top": "buf1"}})
    assert err and "files or the sources" in msg
    err, msg = call("is_implementation", {"contract": slot, "rtl": rtl, "smv": "MODULE main"})
    assert err and "give one of" in msg


def test_engines():
    args = {"phi": "cnt = 254 & G (cnt' = cnt + 1)", "psi": "X (cnt = 0)",
            "variables": {"cnt": "word[8]"}}
    err, r = call("implies", {**args, "backend": "nuxmv/bdd"})
    assert not err and r["status"] == "invalid" and r["backend"] == "nuxmv/bdd"
    err, r = call("implies", {**args, "backend": "nuxmv/portfolio", "timeout": 60})
    assert not err and r["status"] == "invalid"
    err, r = call("implies", {**args, "backend": "nuxmv/sat"})
    assert err


def test_real_variables():
    mode = {"name": "Mode", "inputs": {"kias": "real"}, "outputs": {"wing": "bool"},
            "guarantees": ["G (kias > 40 -> X wing)", "G (kias <= 30.5 -> X !wing)"]}
    spec = {"name": "Spec", "inputs": {"kias": "real"}, "outputs": {"wing": "bool"},
            "guarantees": ["G (kias > 45 -> X wing)"]}
    err, r = call("refines", {"refined": mode, "abstract": spec})
    assert not err and (r["status"], r["reals"]) == ("valid", "regions")
    err, r = call("refines", {"refined": spec, "abstract": mode})
    assert not err and r["status"] == "invalid"
    trace = r["guarantees"]["trace"]
    assert all(isinstance(s["kias"], (int, float, str)) for s in trace["prefix"] + trace["loop"])


def test_visualize(tmp_path):
    a = {"name": "A", "inputs": {"x": "bool"}, "outputs": {"y": "bool"}, "guarantees": ["G (x -> y)"]}
    b = {"name": "B", "inputs": {"y": "bool"}, "outputs": {"z": "bool"}, "guarantees": ["G (y -> z)"]}
    top = {"name": "Top", "inputs": {"x": "bool"}, "outputs": {"y": "bool", "z": "bool"},
           "guarantees": ["G (x -> z)"]}
    out = tmp_path / "plan.html"
    err, r = call("visualize", {"contracts": [a, b, top], "draw": ["A+B"],
                                "refines": [["A+B", "Top"]], "check": True, "verify": True,
                                "output": str(out)})
    assert not err and r["page"] == str(out) and "elk" in out.read_text()
    assert r["boxes"][0]["box"] == "Top" and r["boxes"][0]["refines"] == "valid"
    assert {b["box"] for b in r["boxes"]} == {"Top", "A", "B"}
    # nothing said: put together by their ports, and the refinement checked
    err, r = call("visualize", {"contracts": [a, b, top], "output": str(out)})
    assert not err and r["boxes"][0]["box"] == "Top" and r["boxes"][0]["refines"] == "valid"
    err, r = call("visualize", {"contracts": [a, b], "open": ["A"], "output": str(out)})
    assert not err and '"open": true' in out.read_text()
    err, r = call("visualize", {"contracts": [a], "text": "NAME: s;"})
    assert err and "one of" in r


def _z3():
    try:
        import z3  # noqa: F401
        return True
    except ImportError:
        return False


z3_only = pytest.mark.skipif(not _z3(), reason="z3 not installed")


@z3_only
def test_repair_reals_holds_and_impossible():
    # Brake 1 of the braking demo: 3.05 on its own path, plus a delay of 1
    path = {"name": "Path", "inputs": {"t": "real", "d": "real"}, "outputs": {"b": "real"},
            "assumptions": ["d - t <= 1"], "guarantees": ["b - t <= d - t + 3.05"]}
    bound = {"name": "Bound", "inputs": {"t": "real", "d": "real"}, "outputs": {"b": "real"},
             "constants": {"lam": 4}, "assumptions": ["d - t <= 1"],
             "guarantees": ["b - t <= lam"]}
    err, r = call("repair", {"check": "refines", "refined": path, "abstract": bound,
                             "parameters": {"lam": {"low": 0, "high": 10}}})
    assert not err and r["status"] == "repaired" and r["values"] == {"lam": 4.05}, r
    assert r["optimal"] and r["check"]["status"] == "valid"
    # the value found passes the direct check, and repair at that value is a verification
    fixed = {**bound, "constants": {"lam": 4.05}}
    assert call("refines", {"refined": path, "abstract": fixed})[1]["status"] == "valid"
    err, r = call("repair", {"check": "refines", "refined": path, "abstract": fixed,
                             "parameters": {"lam": {"low": 0, "high": 10}}})
    assert not err and r["status"] == "holds" and r["cost"] == 0
    err, r = call("repair", {"check": "refines", "refined": path, "abstract": bound,
                             "parameters": {"lam": {"low": 0, "high": 3}}})
    assert not err and r["status"] == "impossible"


def test_repair_integer_ltl_against_direct_checks():
    spec = """NAME: wait;
CONTRACT Counter:
    output integer (0:9) variable n;
    Assumptions:
        true;
    Guarantees:
        n = 0;
        G ((n < 3 -> n' = n + 1) & (n >= 3 -> n' = n));
CONTRACT Bound:
    output integer (0:9) variable n;
    integer constant k 1;
    Assumptions:
        true;
    Guarantees:
        G (n <= k);
"""
    err, d = call("parse_spec", {"text": spec})
    assert not err, d
    cs = {c["name"]: c for c in d["contracts"]}
    counter, bound = cs["Counter"], cs["Bound"]
    assert bound["constants"] == {"k": 1}
    if not _z3():
        err, r = call("repair", {"check": "refines", "refined": counter, "abstract": bound,
                                 "parameters": {"k": {"low": 0, "high": 9, "integer": True}}})
        assert not err and r["status"] == "unknown" and "z3" in r["reason"]
        return
    err, r = call("repair", {"check": "refines", "refined": counter, "abstract": bound,
                             "parameters": {"k": {"low": 0, "high": 9, "integer": True}}})
    assert not err and r["status"] == "repaired" and r["values"] == {"k": 3}, r
    passing = [k for k in range(10) if call("refines", {
        "refined": counter, "abstract": {**bound, "constants": {"k": k}}})[1]["status"] == "valid"]
    assert min(passing) == 3


@z3_only
def test_repair_existential_and_implementation():
    c = {"name": "C", "outputs": {"x": [0, 9]}, "constants": {"k": 7},
         "guarantees": ["G (x >= k)", "G (x <= 5)"]}
    err, r = call("repair", {"check": "verify", "contract": c,
                             "parameters": {"k": {"low": 0, "high": 9, "integer": True}}})
    assert not err and r["status"] == "repaired" and r["values"] == {"k": 5}, r
    spec = {"name": "S", "outputs": {"y": [0, 9]}, "constants": {"k": 1},
            "guarantees": ["G (y <= k)"]}
    err, r = call("repair", {"check": "impl", "contract": spec, "implementation": "G (y = 2)",
                             "parameters": {"k": {"low": 0, "high": 9, "integer": True}}})
    assert not err and r["status"] == "repaired" and r["values"] == {"k": 2}, r


def test_repair_errors():
    c = {"name": "C", "outputs": {"x": [0, 9]}, "constants": {"k": 7}, "guarantees": ["G (x <= k)"]}
    err, text = call("repair", {"check": "verify", "contract": c,
                                "parameters": {"m": {"low": 0, "high": 9}}})
    assert err and "not a constant" in text
    err, text = call("repair", {"check": "refines", "refined": c,
                                "parameters": {"k": {"low": 0, "high": 9}}})
    assert err and "abstract" in text


C_FILE = """int clamp(int x)
    __CPROVER_requires(x >= 0 && x <= 1000)
    __CPROVER_ensures(__CPROVER_return_value <= 100)
{ return x > 100 ? 100 : x; }

int half(int x) { return x / 2; }
"""


def test_contracts_written_in_c():
    error, out = call("parse_c", {"text": C_FILE})
    assert not error, out
    named = {c["name"]: c for c in out["contracts"]}
    assert set(named) == {"clamp", "half"} and named["half"]["guarantees"] == []
    from chase_cps.backends import ADAPTERS as A
    if not (A["esbmc"].available() or A["cbmc"].available()):
        pytest.skip("ESBMC or CBMC not installed")
    error, out = call("check_c", {"text": C_FILE})
    assert not error, out
    assert out["functions"]["clamp"]["status"] == "valid"
    assert out["functions"]["half"]["check"] == "safe"


def test_an_smv_model_with_its_specifications():
    smv = ("MODULE main\nIVAR go : boolean;\nVAR on : boolean;\nASSIGN init(on) := FALSE;\n"
           "next(on) := go;\nLTLSPEC G (go -> X on)\n")
    error, out = call("parse_smv", {"text": smv})
    assert not error, out
    (c,) = out["contracts"]
    assert c["inputs"] == {"go": "bool"} and len(c["guarantees"]) == 1


def test_refinement_in_continuous_time():
    ports = {"inputs": {"u": [-1, 1]}, "outputs": {"x": [-30, 30]}}
    plant = {"name": "Plant", "guarantees": ["x = 0", "G (x' = x + u)"], **ports}
    req = lambda limit: {"name": "Req", "guarantees": [f"G[0s,8s] (x <= {limit})"], **ports}
    status = lambda limit, **kw: call("refines", {"refined": plant, "abstract": req(limit),
                                                  "period": 1, **kw})[1]["status"]
    assert status(10) == "valid"                         # at the samples
    assert status(10, lipschitz={"x": 1}) == "unknown"   # between them, not shown
    assert status(11, lipschitz={"x": 1}) == "valid"


def test_refines_names_the_inputs_the_abstract_contract_does_not_have():
    parts = {"name": "Parts", "inputs": {"raw": "bool", "enable": "bool"}, "outputs": {"y": "bool"},
             "guarantees": ["G ((raw & enable) -> y)"]}
    spec = {"name": "Spec", "inputs": {"raw": "bool"}, "outputs": {"y": "bool"},
            "guarantees": ["G (raw -> y)"]}
    error, out = call("refines", {"refined": parts, "abstract": spec})
    assert not error and out["status"] == "invalid" and "enable" in out["note"]


def test_times_without_a_period():
    c = {"name": "Req", "outputs": {"x": [0, 9]}, "guarantees": ["G[0s,5s] (x <= 5)"]}
    error, out = call("refines", {"refined": c, "abstract": c})
    assert error and "give the period" in out


@pytest.mark.skipif(not ADAPTERS["z3"].available(), reason="z3 not installed")
def test_compose_and_divide_with_eliminate():
    # Nuzzo et al., MEMOCODE 2014, Fig. 1: y connects L to Div and is removed.
    legacy = {"name": "L", "inputs": {"x": "real"}, "outputs": {"y": "real"},
              "guarantees": ["y > x"]}
    div = {"name": "Div", "inputs": {"y": "real"}, "outputs": {"z": "real"},
           "assumptions": ["y != 0"], "guarantees": ["z = 1 / y | y = 0"]}
    err, sys_ = call("compose", {"contracts": [legacy, div], "eliminate": True})
    assert not err and sys_["inputs"] == {"x": "real"} and sys_["outputs"] == {"z": "real"}
    assert sys_["assumptions"] == ["0 <= x"]
    spec = {"name": "S", "inputs": {"x": "real"}, "outputs": {"z": "real"},
            "assumptions": ["x >= 0"], "guarantees": ["z > 0 & x * z < 1"]}
    err, q = call("divide", {"system": spec, "part": div, "eliminate": True})
    assert not err and q["inputs"] == {"x": "real"} and q["outputs"] == {"y": "real"}
    err, msg = call("compose", {"contracts": [legacy, div], "eliminate": True,
                                "discharge": True})
    assert err and "exclusive" in msg
