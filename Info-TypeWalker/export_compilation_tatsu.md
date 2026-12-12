## Assistant

The project already does exactly this in `parser_manager.py`, so you can reuse the same approach.

## Save the compiled parser

`tatsu` can emit the parser (and model classes) as Python source:

```python
import tatsu
from iheartla.la_grammar.LA_ebnf import LA

src   = tatsu.to_python_sourcecode(LA, name="la")
model = tatsu.to_python_model(LA, name="la")
model = model.replace(
    "from __future__ import print_function, division, absolute_import, unicode_literals", "")

with open("la_parser.py", "w") as f:
    f.write(src + model)
```

`name="la"` produces the classes `laParser` and `laModelBuilderSemantics` (parser_manager uses `name="grammar<md5>"`, hence `grammar<md5>Parser`). See `save_grammar` at `parser_manager.py:216-222`.

## Parse later from that file

```python
import importlib.util

spec = importlib.util.spec_from_file_location("la_parser", "la_parser.py")
mod  = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

parser = mod.laParser(semantics=mod.laModelBuilderSemantics())
ast    = parser.parse(example, parseinfo=True)
```

This is the same load path used by `ParserFileManager.load_parsers` at `parser_manager.py:162-174`.

## Notes

- In `test/test_typeWalker.py` you can do the `to_python_sourcecode`/`to_python_model` once, keep `la_parser.py` on disk, and then every test run just loads it instead of the ~16s `tatsu.compile`.
- A saved file is static: it won't include the runtime grammar patching (`ids`/`funcs`/`pkg`) that `get_parser` injects in debug mode (`gen_parser_code`, `parser_manager.py:257`). If you need that, use `ParserManager.get_parser(...)` or the shipped `la_local_parsers/default_parser.py` + its `modify_default_parser`.
- For updating the checked-in parsers after grammar edits, use the `--regenerate-grammar` workflow (`DEBUG_PARSER = True` in `la_helper.py`, then `python -m iheartla --regenerate-grammar`), which repopulates `la_local_parsers/`.

---

