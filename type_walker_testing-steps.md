## User

I want to test the type_walker changes I have added. I want to test this using the grammar I defined for induction, but without needing the codegen or other modules. Ideally, the test would take some plain text as input, process it with a parser generated from the LA grammar, walk the generated AST and print the resulting IR tree in a way that can be analysed. What should my test file do so that I can view the generated structure and check if there are any compilation errors?

---
## Assistant

Your test should **bypass `parser.py`/`parse_la()`** (they import codegens and use the stale precompiled parsers) and drive the two pieces you care about directly: TatSu + `TypeWalker`.

```python
# test/test_induction_ir.py
import traceback
import tatsu
from iheartla.la_grammar.LA_ebnf import LA
from iheartla.la_parser.type_walker import TypeWalker
from iheartla.la_parser.ir import IRNode

SOURCE = "Proof: Induction(n); IH: $n = $n; Base: n=0; 0 = 0; IS: n=>n+1; $IH-h + $IH-c = $n + 1"

def dump(value, label="", depth=0, seen=None):
    seen = seen if seen is not None else set()
    pad = "  " * depth
    if isinstance(value, IRNode):
        if id(value) in seen:
            print(f"{pad}{label}: <already seen>")
            return
        seen.add(id(value))
        print(f"{pad}{label or type(value).__name__} [{value.node_type.name}] {value.raw_text!r}")
        for key, child in vars(value).items():
            if key in ("parent", "parse_info", "raw_text", "la_type"):
                continue
            if isinstance(child, (IRNode, list, tuple, dict)):
                dump(child, key, depth + 1, seen)
            elif child is not None:
                print(f"{pad}  {key}: {child!r}")
    elif isinstance(value, (list, tuple)):
        for i, child in enumerate(value):
            dump(child, f"{label}[{i}]", depth, seen)
    elif isinstance(value, dict):
        for key, child in value.items():
            dump(child, f"{label}.{key}", depth, seen)
    else:
        print(f"{pad}{label}: {value!r}")

parser = tatsu.compile(LA, asmodel=True)  # builds from la_grammar, not la_local_parsers

try:
    model = parser.parse(SOURCE, parseinfo=True)          # AST with .parseinfo/.text
    tw = TypeWalker()
    tw.walk(model, pre_walk=True)                         # pass 1: collect symbols
    tw.reset_state(SOURCE)
    tw.def_use_mode = False                              # show real AssertionErrors
    ir = tw.walk(parser.parse(SOURCE, parseinfo=True))    # pass 2: full IR

    dump(ir.stat)                                          # BlockNode -> stmts
    print("symtable:", sorted(tw.symtable))
    print("parameters:", tw.parameters, "ret:", tw.ret_symbol)
except tatsu.exceptions.FailedParse as e:
    print("GRAMMAR ERROR:", e)
except AssertionError as e:
    print("TYPEWALKER ASSERTION:", e)
except Exception:
    traceback.print_exc()
```

Key points:

- `asmodel=True` is essential: `TypeWalker` dispatches on `walk_<RuleName>` and expects TatSu model nodes with named fields.
- Walk twice: the first pass (`pre_walk=True`) only registers symbols; `reset_state()` + second walk produces the real IR, matching `get_start_node`/`parse_ir_node` (`parser.py:232-247`, `:380-382`).
- `def_use_mode = False` is important while debugging: the default retry loop catches `AssertionError` and hides it behind retries (`type_walker.py:704-712`).
- Don't use `IRPrinter`: it inherits the broken dispatch in `ir_visitor.py:373` (`InductionType`) and prints expressions, not a tree. A plain recursive dump over `IRNode`/`BlockNode.stmts` avoids codegen entirely.
- With your current code this test should expose exactly the remaining bugs: `walk_InductionIdentifier` else-branch using `node.ihop.value`, `node.content` in `walk_IdentifierAlone`, and `equality_info.copy()`.
- If you later want the production pipeline, set `DEBUG_PARSER = True` before importing `parser.py` and add `INDUCTION` to `SIMPLIFIED`; otherwise `get_default_parser()` still returns the old cached parser. `tatsu` also needs to be installed (`pip install -r requirements.txt`); it isn't installed in this environment.

---

1. Open la_grammar/LA_ebnf.py, take the LA grammar string, and compile it with TatSu using asmodel=True so named AST nodes are produced.
2. Open your induction snippet as a plain string. Ask the compiled parser to parse it with parseinfo=True; on failure, print the grammar error and stop.
3. Open type_walker.py, create a fresh TypeWalker, and do a pre-walk over the AST (walk(model, pre_walk=True)). This only registers names; ignore its IR.
4. Reset the walker state (reset_state(source)) and switch off def_use_mode so assertions are not swallowed by the retry loop.
5. Parse the same snippet a second time and do the full walk (walk(model)). The result is the StartNode containing the real IR.
6. From that StartNode, take .stat.stmts (the BlockNode statement list). For each statement, recursively print the IR tree: node type, raw text, and child nodes, skipping parent, parse_info and la_type to avoid cycles/noise.
7. Print the walker’s final symtable, parameters and ret_symbol so you can check what the type walker registered.
8. Wrap parsing + both walks in error handling: report FailedParse as a grammar problem, AssertionError as a type-check failure, and anything else with a full traceback (this catches the remaining None-attribute bugs).
9. Inspect the output: look for an Induction statement, its child IR nodes, ChainEquality steps, and the $n/$IH- symbols or keywords recorded by the walker. Avoid parser.py and IRPrinter entirely — they pull in codegen and the stale cached parsers.
