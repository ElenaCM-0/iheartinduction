import json
import sys
import unittest
import traceback
sys.path.append('./')
from iheartla.la_grammar.LA_ebnf import LA
from iheartla.la_parser.type_walker import TypeWalker
import tatsu
from tatsu.util import asjson

example = '''Proof: Induction(n)
\tIH:
\t\tsum_(i for i <= $n) i = $n($n+1)/2

\tBase: n=1
\t\tsum_(i for i <= 1) 1 = 1 = 1⋅(2)/2

\tIS: n=>n+1
\t\tsum_(i for i <= $s) i = $IHh + $s = $IHc + $s = $n($n+1)/2 + $s⋅2/2 = $s($n + 2)/2 = frac{($s)⋅($n + 1 + 1)}{2}
        '''

class GrammarTest(unittest.TestCase):
    def testGrammar(self):
        try:
            model = tatsu.compile(LA, asmodel = True)
        except Exception as e:
            self.fail("Unexpected exception 1 %s" % e)

        assert True

        try:
            ast = model.parse(example, parseinfo = True) # , trace=True) # Activate for debug
        except Exception as e:
            self.fail("Unexpected exception 2 %s" % e)

        walker = TypeWalker()

        try:
            walker.walk(ast, pre_walk=True)
            walker.reset_state(example)
        except Exception as e:
            self.fail("Unexpected exception 3 %s" % e)

        try:
            walker.def_use_mode = False
            node = walker.walk(ast)
        except Exception as e:
            print("Unexpected exception 4")
            print(traceback.format_exc())
            return

        print(node.stat)
        