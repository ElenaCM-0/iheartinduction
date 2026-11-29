# Mis apuntes

Eres tú el que decide si walkear los hijos o no

# What `TypeWalker` does

`TypeWalker` (`iheartla/la_parser/type_walker.py:221`) is the semantic-analysis and
lowering pass of the I❤️LA compiler. It is a TatSu `NodeWalker` subclass, so TatSu
dispatches each grammar node to a method named after the grammar rule (`walk_Start`,
`walk_Assignment`, `walk_Matrix`, ...). Instead of returning plain values, every
`walk_*` returns a `NodeInfo` (`iheartla/la_parser/la_types.py:300`):

```python
NodeInfo(la_type, content, symbols, ir)
```

- `la_type` — inferred I❤️LA type (`ScalarType`, `MatrixType`, `VectorType`,
  `SequenceType`, `SetType`, `FunctionType`).
- `content` — a canonical value used by the parent rule: usually a symbol name, a
  symbolic dimension string, an `int` for numeric literals, or a nested list of IR
  nodes for matrix literals.
- `symbols` — the set of free symbols covered by the subtree (used for dependency
  tracking, imports, optimization, and code generation).
- `ir` — the constructed intermediate-representation node.

So the walker does two jobs in one pass: it performs **type checking / inference** and
it **lowers the parse tree into typed IR**. The IR classes live in
`iheartla/la_parser/ir.py`; semantic types live in `iheartla/la_parser/la_types.py`.

## Where it fits in the pipeline

```
.ihla source
  -> default TatSu parser (simplified grammar)          parser.py:465
  -> TypeWalker.walk(model, pre_walk=True)              parser.py:232-236
       collects parameters, types, local-function signatures, multi-word symbols
  -> parse_ir_node patches the grammar with those names parser.py:239-375
  -> parser.parse(content) again                        parser.py:377
  -> TypeWalker.reset_state + TypeWalker.walk(model)    parser.py:380-382
       full semantic pass, builds the final typed IR
  -> walk_model(target, type_walker, start_node)        parser.py:88-98
       each code generator consumes the IR and the walker state
```

The first walk is deliberately shallow (`walk_Start` returns before
`gen_block_node` when `pre_walk` is true, `type_walker.py:636-637`). Its main products
are the parameter list, the symbol table, local function signatures, and the
`multi_lhs_list` of multi-word identifiers, which `parser.py:287` consumes via
`get_func_symbols()` and injects into the second-parser grammar. The second walk then
does the real work.

`parse_ir_node` supports both entry styles: if it receives no `start_node` it does the
pre-walk itself (`parser.py:243-247`); `compile_la_content` already obtained one through
`get_start_node` (`parser.py:475`) and passes it in (`parser.py:491`). Imported modules
are compiled recursively and their symbol tables are merged into the main walker
(`parser.py:288-324`, `parser.py:381`).

## Main responsibilities

### 1. Symbol table, scopes, and redeclaration rules

`self.symtable` maps names to `LaVarType` instances. The walker:

- registers `where`/`given` parameters (`walk_WhereCondition`, `type_walker.py:857`);
- registers assignment targets (`walk_Assignment`, `type_walker.py:1335`);
- registers local function signatures (`walk_LocalFunc`, `type_walker.py:1282`);
- temporarily registers summation indices and LHS subscripts as integer scalars, and
  removes them afterwards (`walk_Summation`, `walk_Assignment`);
- rejects re-assignment of an existing symbol and assignment to a parameter, except
  for the legal `+=` / indexed-update forms;
- keeps separate scope-like stores for local functions (`local_func_dict` /
  `func_data_dict`), optimization blocks (`opt_dict`), and the main parameter block
  (`main_param`), selected by `get_cur_param_data()` (`type_walker.py:279`).

`IdentifierAlone` and `Factor` resolve names through `get_sym_type`
(`type_walker.py:474`), which checks the local-function scope first and then the main
symbol table.

### 2. Type inference

`type_inference` (`type_walker.py:3384`) is the central rule table for `+`, `-`, `*`,
`/`, and matrix-row concatenation:

- scalar ± scalar -> scalar; the result is integer only if both operands are integers;
- matrix ± matrix -> matrix with matching rows/cols;
- vector ± vector -> vector with matching length;
- matrix * scalar -> matrix; scalar * any -> that type;
- matrix * matrix -> matrix, requiring `left.cols == right.rows`;
- matrix * vector -> vector, requiring `left.cols == right.rows`, with a `CastNode`
  when a `1 x n` matrix multiplied by a vector degenerates to a scalar;
- vector * matrix -> matrix, inserting a `ToMatrixNode` when needed;
- `/` requires the divisor to be scalar and preserves the dividend's shape.

It also handles **dynamic dimensions** (`DynamicTypeEnum`): when one operand has an
unknown dimension, the walker unifies what it can and defers the rest to generated
runtime assertions. `same_dim_list` and `arith_dim_list` in `ParamsData` record
dimension equalities that code generators later turn into checks.

The result is written onto both the returned `NodeInfo` and the new IR node, so
downstream nodes can rely on `node.la_type`.

### 3. Building the IR

Each `walk_*` method creates the corresponding IR node, attaches `la_type` and
`parse_info`, links children with `set_parent` (weak references, used for ancestor
queries), and returns it. There is no separate "typed AST" phase: parse-tree visiting
and IR construction are interleaved.

Examples:

- arithmetic: `walk_Add` / `walk_Multiply` / `walk_Divide` -> `AddNode`, `MulNode`,
  `DivNode` (`type_walker.py:1192-1272`);
- indexing: `walk_IdentifierSubscript` (`type_walker.py:2290`) turns `A_i`, `A_ij`,
  `A_*j`, sequence-of-matrix indexing, etc. into `SequenceIndexNode`,
  `MatrixIndexNode`, `VectorIndexNode`, or `SeqDimIndexNode`, and computes the
  resulting type;
- summation: `walk_Summation` (`type_walker.py:1528`) -> `SummationNode`;
- operator syntax: `walk_Norm`, `walk_InnerProduct`, `walk_HadamardProduct`,
  `walk_CrossProduct`, `walk_KroneckerProduct`, `walk_Power`, `walk_Solver`,
  `walk_Transpose` (`type_walker.py:1733-1962`);
- matrix literals: `walk_Vector` (`:2769`), `walk_Matrix` (`:2796`), including block
  matrices validated by `check_bmat_validity` (`:3269`);
- conditionals and sparse matrices: `walk_IfCondition` (`:2096`),
  `walk_MultiCondExpr` (`:2643`);
- imports: `walk_Import` (`:1145`) records `DependenceData` for custom modules and
  validates built-in package function names against `self.packages`.

### 4. Subscripts, dimensions, and summation semantics

Subscripts are one of the most important pieces of semantics in I❤️LA. They are not
just indexing syntax; they determine shapes.

- On an RHS, `x_i` is resolved from `x`'s type: indexing a sequence/matrix/vector
  yields its element type; `*` selects a row or column as a vector; multiple
  subscripts walk through nested sequence types.
- On an LHS, subscripts are temporarily inserted into the symbol table as integer
  scalars, and every RHS occurrence of the same subscript is recorded in
  `lhs_sub_dict` / `sum_sym_list`. After walking the RHS, the walker infers whether
  the newly defined symbol is a scalar-indexed **vector**, a **sequence**, or a
  **matrix**, and its dimension (`walk_Assignment`, `type_walker.py:1359-1513`).
  This is how `B_i = A_i` makes `B` a vector with `A`'s dimension.
- In a summation, indices are temporary integer symbols (`walk_Summation`,
  `type_walker.py:1528`). The walker checks that each index is actually used in the
  body, removes the temporaries, and calls `check_sum_subs` (`:1605`) to ensure every
  use of that index agrees on the dimension. Inconsistent dimensions produce a
  positioned error.
- `handle_identifier` (`:3565`) additionally links subscripted parameters with their
  dimension symbols, handling dynamic/ragged dimensions (`w_i` style) and recording
  `dim_dict`, `sub_name_dict`, `subscripts`, and `same_dim_list` for later code
  generation.

### 5. Statement ordering and return-value synthesis

`gen_block_node` (`type_walker.py:675`) implements a definition-before-use solver. In
the default `def_use_mode`, statements may be written in any order; the walker tries
each unvisited statement, snapshots the environment (`push_environment`, `:644`),
walks it, and keeps the change if it succeeds. If it fails with an `AssertionError`,
it rolls back (`pop_environment`, `:660`) and tries another statement. The resulting
list order is the dependency-resolved execution order stored in `BlockNode.stmts`.

If the final top-level statement is an expression rather than an assignment, the
walker invents a symbol named `ret` and records its type (`type_walker.py:692-707`).
This is why the generated functions return something even when the source ends in a
bare expression. `lhs_list`, `ret_symbol`, and `is_generate_ret` communicate this to
the code generators; the generated `ret` is omitted from the glossary JSON
(`gen_json_content`, `type_walker.py:308`).

### 6. Functions

- `walk_FunctionType` (`:1084`) parses a declared function type in a `where` block.
  Vector/matrix dimensions that are not known symbols become template parameters;
  template symbols used in return types are tracked in `ret_symbols`.
- `walk_LocalFunc` (`:1282`) parses a local function definition, registers its
  parameter types, infers the return types from the body, and stores a `FunctionType`
  plus a `LocalFuncData` entry.
- `walk_Function` (`:1993`) checks a call against the signature, instantiates template
  dimensions from the actual argument types, substitutes them into the return type,
  and supports multiple return values (a Python list of types).

### 7. Built-in math functions

Most trig/linear-algebra built-ins have thin `walk_*` wrappers that call
`create_math_node_info` (`:2966`). That helper validates operand kinds and computes
the result type (`trace` -> scalar, `diag` -> vector/matrix, `vec` -> vector,
`det`/`rank` -> scalar, `null`/`orth` -> dynamically-sized matrix, `inv` -> matrix,
etc.). Power suffixes are handled by `create_trig_node_info` (`:3017`).

### 8. Optimization and integrals

`walk_Optimize` (`:1638`) creates an isolated parameter scope, requires the objective
to be scalar, supports `min`, `max`, `argmin`, `argmax`, and records optimized
symbols in `opt_syms`. For `argmin`/`argmax` the result type is the list of base
variable types. `walk_Integral` (`:1715`) similarly introduces a temporary scalar
integration variable and a `DomainNode`.

### 9. Metadata for later phases

After the walk, `TypeWalker` is also a data container consumed by code generation and
by the glossary/comment system:

| State | Meaning |
|---|---|
| `symtable` | final name -> type map |
| `parameters` | ordered `where`/`given` parameters |
| `lhs_list` | assigned symbols, in order, including generated `ret` |
| `ret_symbol` / `is_generate_ret` | return-value symbol |
| `func_data_dict` | local function name -> `LocalFuncData` |
| `opt_dict` / `opt_syms` | optimization scopes / optimized variables |
| `expr_dict` | LHS -> symbols appearing in its defining expression |
| `desc_dict` | symbol descriptions from `where` blocks |
| `import_module_list` | custom-module dependencies |
| `main_param` (`ParamsData`) | dimensions, subscripts, ids, same-dimension sets |
| `tmp_symtable` | optimization-only symbols |
| `multi_lhs_list` | multi-word LHS names needed by the grammar patcher |
| `rhs_raw_str_list` | raw RHS text, used to detect function-call spellings |

`get_func_symbols` (`:364`) produces the function-name/signature map used to patch the
grammar so calls like `my-func(...)` parse. `gen_json_content` (`:308`) packages the
same information into `EquationData` (`:43`) for the glossary JSON.

## How `parser.py` uses the walker

1. `get_type_walker` (`parser.py:133`) keeps one module-global `TypeWalker` and calls
   `reset()` on reuse. This is a performance choice, but it makes the walker stateful
   and not safe for concurrent compilations in the same process.
2. `get_start_node` (`parser.py:232`) runs the pre-walk.
3. `parse_ir_node` (`parser.py:239`) uses the pre-walk results to patch the grammar
   (multi-word identifiers at `:326-357`, function names and signatures at `:358-372`),
   parses again, resets the walker state (`:380`), seeds the symbol table with imported
   module symbols (`:381`), and runs the full walk (`:382`).
4. The returned `type_walker` and `start_node` are passed to `walk_model`
   (`parser.py:88`), which initializes a target code generator from the walker state
   and visits the IR. Every output language (NumPy, Eigen, MATLAB, LaTeX, MathJax,
   MathML, MacroMathjax) reuses the same typed IR; only the final visitor differs.
5. Semantic errors are raised as `AssertionError` with messages built by
   `get_err_msg_info(...)`; `compile_la_content`, `parse_and_translate`, and
   `compile_la_file` catch them and surface them as user-facing errors.

## A small trace: `y = A x`

1. `walk_Start` extracts parameters and then walks the assignment statement.
2. `walk_Assignment` walks the LHS `y`; since it has no subscript, it only requires
   that `y` is not already defined and not a parameter.
3. The RHS is `walk_Multiply`:
   - `walk_IdentifierAlone` resolves `A` and `x` through the symbol table;
   - `type_inference(INF_MUL, A:MatrixType, x:VectorType)` checks
     `A.cols == x.rows` and returns `VectorType(rows=A.rows)`;
   - a `MulNode` with that `la_type` is created.
4. The assignment stores `y -> VectorType(rows=A.rows)` in `symtable`.
5. `gen_block_node` places the `AssignNode` in the `BlockNode`, and later
   `walk_model` hands the typed IR to e.g. `CodeGenNumpy`.

## Practical consequences for extending I❤️LA

- A new grammar rule needs a matching `walk_*` method here. Without it, TatSu falls
  back to `walk_object`, which raises `Exception('Unexpected type ... walked')`
  (`type_walker.py:540`).
- This is where semantic rules belong: shape checks, integer/index checks, symbol
  existence, and dynamic-dimension unification. The IR node and the code generators
  only need the resulting `la_type` and structural information.
- The walker mutates global state (`symtable`, `sum_subs`, `lhs_sub_dict`, etc.) while
  descending. Use `push_environment`/`pop_environment` if you add speculative or
  scope-local walking.
- Statement-level features must integrate with `walk_Start` and `gen_block_node`,
  because that is where top-level statements and the synthetic return symbol are
  assembled.
- Changing the type system means updating `la_types.py`, `type_inference`, and every
  code generator that interprets the affected type attributes (for example `sparse`,
  `block`, `list_dim`, `index_var`, `value_var`, or dynamic dimension flags).
