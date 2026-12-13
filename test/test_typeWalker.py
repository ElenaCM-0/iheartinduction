import json
import sys
import unittest
import traceback
sys.path.append('./')
from iheartla.la_grammar.LA_ebnf import LA
from iheartla.la_parser.type_walker import TypeWalker
import tatsu

example = '''Proof: Induction(n)
\tIH:
\t\tsum_(i for i <= $n) i = $n($n+1)/2

\tBase: n=1
\t\tsum_(i for i <= 1) 1 = 1 = 1⋅(2)/2

\tIS: n=>n+1
\t\tsum_(i for i <= $s) i = $IH-h + $s = $IH-c + $s = $n($n+1)/2 + $s⋅2/2 = $s($n + 2)/2 = frac{($s)⋅($n + 1 + 1)}{2}
        '''

class GrammarTest(unittest.TestCase):
    def testGrammar(self):
        try:
            import importlib.util

            spec = importlib.util.spec_from_file_location("la_parser", "test/parser.py")
            mod  = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            parser = mod.laParser(semantics=mod.laModelBuilderSemantics())
            ast    = parser.parse(example, parseinfo=True)
        except Exception as e:
            self.fail("Unexpected exception 1 %s" % e)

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
            self.fail()

        assert node.stat.stmts, "Returned empty statement list"
        assert len(node.stat.stmts) == 1, "Returned multiple statements in the list"
        assert type(node.stat.stmts[0]).__name__ == 'InductionNode', "Did not return an induction node"
        induction_nod = node.stat.stmts[0]

        print(induction_nod.get_print_node_str(0, ''))

        print("symtable:", sorted(walker.symtable))
        print("parameters:", walker.parameters, "ret:", walker.ret_symbol)
        
        