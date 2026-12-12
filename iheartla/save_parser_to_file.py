import tatsu
from iheartla.la_grammar.LA_ebnf import LA

src   = tatsu.to_python_sourcecode(LA, name="la")
model = tatsu.to_python_model(LA, name="la")
model = model.replace(
    "from __future__ import print_function, division, absolute_import, unicode_literals", "")

with open("test/parser.py", "w") as f:
    f.write(src + model)