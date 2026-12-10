"""LLM-backed fixer for rtllint.repair_loop, using a local Ollama server (no tool-calling needed).

The model PROPOSES a corrected file; the linter VERIFIES it. A model that ignores the
instructions simply fails the next lint round, so a bad answer can't be reported as success.
"""
import json
import re
import urllib.request

PROMPT = """You are fixing Verilog coding-rule violations. Rules:
- Inside clocked always blocks (posedge/negedge) use nonblocking assignments (<=), never =.
- Inside combinational always blocks use blocking assignments (=), never <=.
- Combinational blocks use @(*) as the sensitivity list.
- Every combinational case statement needs a default branch that assigns the output.
Change as little as possible. Keep the module name, ports and all existing logic.

Violations found by the checker:
{violations}

Verilog file:
```verilog
{source}```

Reply with ONLY the complete corrected Verilog file in one ```verilog block."""


def extract_code(text):
    m = re.search(r"```(?:verilog|systemverilog|v)?\s*\n(.*?)```", text, flags=re.S | re.I)
    code = m.group(1) if m else text
    return code if code.endswith("\n") else code + "\n"


def make_ollama_fixer(model, host="http://localhost:11434", timeout=180, opener=urllib.request.urlopen, stats=None):
    def fixer(source, violations):
        listing = "\n".join(f"- line {v.line}: [{v.rule}] {v.message}" for v in violations)
        body = {"model": model, "prompt": PROMPT.format(violations=listing, source=source), "stream": False,
                "options": {"temperature": 0, "num_predict": 700}}
        req = urllib.request.Request(f"{host}/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with opener(req, timeout=timeout) as resp:
            data = json.load(resp)
        if stats is not None:
            stats["calls"] = stats.get("calls", 0) + 1
        return extract_code(data.get("response", ""))
    return fixer
