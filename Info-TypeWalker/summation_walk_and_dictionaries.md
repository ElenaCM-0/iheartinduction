# `walk_Summation` and the TypeWalker dictionaries

This note explains two things:

1. what `TypeWalker.walk_Summation` does, step by step, including the state it pushes
   and pops, and what ends up in the IR;
2. the dictionaries owned by `TypeWalker`, what each one contains, and where it is
   mutated.

References are `file:line` relative to the repository root.

### Terminology: LHS and RHS

In this document, **LHS** (left-hand side) and **RHS** (right-hand side) refer to the
two sides of an I❤️LA **assignment**, not to the operands of a binary operator:

```
        LHS              RHS
         |                |
         v                v
         y   =   sum_i A_i
        B_i  =   sum_j A_i,j
```

- **LHS** is the symbol being defined, i.e. everything before the assignment operator
  (`=` as well as `+=`, etc.). In `walk_Assignment` it is `node.left` and becomes
  `assign_node.left`.
- **RHS** is the expression that computes the value, i.e. everything after the
  operator. It is `node.right` and becomes `assign_node.right`.

So in `B_i = sum_j A_i,j`:

- the LHS is `B_i`; the letter `i` here is an **output/free subscript** that says which
  element of `B` is being defined;
- the RHS is `sum_j A_i,j`; the letter `j` is the **summation/bound subscript** local to
  the sum, while `i` is a free subscript inherited from the LHS;
- the RHS also contains every RHS occurrence of the LHS subscript (`A_i,j` in this
  example), which is what `lhs_sub_dict` records so the walker can infer `B`'s size.

When the note says "LHS type", "RHS symbols", "LHS subscript", or "RHS index node", it
always means the assignment side described above. When it means the left/right child of
an expression node (for example `AddNode.left` / `AddNode.right`), it says so
explicitly.

---

## 1. Where summation sits

### grammar

`iheartla/la_grammar/operators_ebnf.py:66` defines four surface forms, all producing a
`Summation` node:

```
sum_operator::Summation
    = SUM '_' sub:identifier_alone {hspace}+ exp:term
    | SUM '_' sub:identifier_alone &'(' {hspace} exp:term
    | SUM '_(' {hspace} id:identifier_alone {hspace} 'for' {hspace} cond:if_condition {hspace} ')' {hspace}+ exp:term
    | SUM '_(' {hspace} enum+:identifier_alone {{hspace} ',' {hspace} enum+:identifier_alone} {hspace} IN {hspace} range:(function_operator | identifier_alone) {hspace} ')' {hspace}+ exp:term
    ;
```

So `walk_Summation` (`iheartla/la_parser/type_walker.py:1528`) sees four shapes:

| Source form | Node fields present |
|---|---|
| `sum_i A_i` | `node.sub`, `node.exp` |
| `sum_i(A_i)` | `node.sub`, `node.exp` |
| `sum_(i for i <= n) A_i` | `node.id`, `node.cond`, `node.exp` |
| `sum_(i,j in range(...)) A_i,j` | `node.enum` (list), `node.range`, `node.exp` |

The IR node is `SummationNode` (`iheartla/la_parser/ir.py:628`):

```python
sub, exp, id, cond, symbols, symbol, content, sym_dict, enum_list, range
```

`sub`/`id`/`enum_list` describe the index or indices, `range`/`cond` describe the
iteration domain, `exp` is the body, `symbol` is a generated accumulator name, and
`sym_dict` is the type-checking metadata that code generation reuses to choose loop
bounds.

### the three stacks involved

`walk_Summation` is stack-based. The important state is not the `INSIDE_SUMMATION`
keyword; it is these parallel lists:

| State | Meaning |
|---|---|
| `sum_subs` | stack of currently-active summation indices (`'i'`, `'j'`, ...) |
| `sum_sym_list` | stack of per-index dicts `{main_identifier: [subscripts...]}` recording how each index is used |
| `sum_conds` | stack of one flag per summation (whether this summation used the `for` form) |

`sum_subs` and `sum_sym_list` are per **index**, so a two-index `sum_(i,j in ...)`
pushes two entries. `sum_conds` is per **summation**, so it pushes one entry even for
two indices.

Note: `kwargs[INSIDE_SUMMATION] = True` is set at `:1530`, but nothing in the codebase
reads it (`grep` finds only the constant definition, the helper `is_inside_sum`, and
this write). It is effectively dead code. The real context is `sum_subs` /
`sum_sym_list`, which are inspected by `walk_IdentifierSubscript`.

---

## 2. `walk_Summation` step by step

### 2.1 Setup

```python
def walk_Summation(self, node, **kwargs):
    self.logger.debug(...)
    kwargs[INSIDE_SUMMATION] = True
    subs_list = []
    ir_node = SummationNode(parse_info=node.parseinfo)
```

A fresh `SummationNode` is created and `subs_list` will collect the index names handled
by this particular summation.

### 2.2 Register the index / indices

There are three branches.

**a. Condition form (`sum_(i for cond)`)**

```python
if node.cond:
    self.sum_sym_list.append({})          # one empty per-index dict
    id_info = self.walk(node.id, **kwargs)
    self.sum_subs.append(id_info.content) # 'i'
    self.sum_conds.append(True)
    ir_node.id = id_info.ir
    ...
    assert subs not in self.symtable, ...
    self.symtable[subs] = ScalarType(index_type=False, is_int=True)
    subs_list.append(subs)
    ir_node.cond = self.walk(node.cond, **kwargs).ir
```

The index is made a temporary integer scalar in `symtable` so expressions in both the
condition and the body can resolve it. The condition itself is walked **while the index
is already in scope**, because `i <= n` mentions `i`.

**b. Enumerated form (`sum_(i,j in range)`)**

```python
if node.enum:
    for cur_id_raw in node.enum:
        self.sum_sym_list.append({})
        enum = self.walk(cur_id_raw)
        subs_list.append(enum.content)
        assert enum.content not in self.symtable, ...
        self.symtable[enum.content] = ScalarType(index_type=False, is_int=True)
        self.sum_subs.append(enum.content)
    self.sum_conds.append(False)
    range_info = self.walk(node.range, **kwargs)
    ir_node.enum_list = subs_list
    ir_node.range = range_info.ir
```

Every enumerated index is pushed before the body is walked, and `node.range` is walked
after they are all in scope.

**c. Plain form (`sum_i`)**

```python
else:
    self.sum_sym_list.append({})
    sub_info = self.walk(node.sub)
    self.sum_subs.append(sub_info.content)
    self.sum_conds.append(False)
    ir_node.sub = sub_info.ir
    ir_node.id = sub_info.ir
    ...
    self.symtable[subs] = ScalarType(index_type=False, is_int=True)
    subs_list.append(subs)
```

In every branch the guard is the same: an index must not already be a real symbol, and
it is inserted into `symtable` only temporarily.

### 2.3 Walk the body and synthesize the accumulator

```python
new_id = self.generate_var_name("sum")   # sum_0, sum_1, ...
ret_info = self.walk(node.exp, **kwargs)
ir_node.exp = ret_info.ir
ret_info.ir.set_parent(ir_node)
ret_type = ret_info.la_type
self.symtable[new_id] = ret_type
ret_info.symbol = new_id
ir_node.la_type = ret_info.la_type
ir_node.symbols = ret_info.symbols
ir_node.symbol = ret_info.symbol
ir_node.content = ret_info.content
```

The body's type **is** the summation's type: a sum of scalars is a scalar, a sum of
matrices is a matrix, etc. `generate_var_name` produces a collision-free accumulator
name (`sum_0`) which is stored in `symtable` and exported as `ir_node.symbol`. Code
generators use that name as the result variable (for example in
`codegen_numpy.py:591`, `assign_id = node.symbol`).

At this point the RHS body has already called `walk_IdentifierSubscript`, which fills
`sum_sym_list`.

### 2.4 Update the per-index usage map

This is the least obvious part. When the walker sees an indexed identifier on the RHS,
`walk_IdentifierSubscript` calls `update_sub_sym_lists` (`:2323`) with the identifier's
base name and its subscript list. `update_sub_sym_lists` updates **both** the LHS
subscript maps and every active summation map:

```python
def update_sub_sym_list(self, main_sym, right_sym_list, lhs):
    if lhs:
        subs_list = self.lhs_subs
        sub_sym_list = self.lhs_sym_list
    else:
        subs_list = self.sum_subs
        sub_sym_list = self.sum_sym_list
    for sub_index in range(len(subs_list)):
        sub_sym = subs_list[sub_index]
        if sub_sym in right_sym_list:
            cur_dict = sub_sym_list[sub_index]
            if main_sym in cur_dict:
                ... merge subscript positions ...
            else:
                cur_dict[main_sym] = right_sym_list
```

So for `sum_i A_i`:

```
sum_subs      = ['i']
sum_sym_list  = [{ 'A': ['i'] }]
```

For `sum_i L_i,j`:

```
sum_sym_list  = [{ 'L': ['i', 'j'] }]
```

For nested `sum_i sum_j A_i,j` the lists contain both `'i'` and `'j'`, and the same
identifier gets recorded in both per-index dicts:

```
sum_subs      = ['i', 'j']
sum_sym_list  = [{ 'A': ['i', 'j'] }, { 'A': ['i', 'j'] }]
```

This mapping is what lets the walker answer: "for the index I am summing over, which
dimension of which tensor does it come from?"

### 2.5 Pop the stack and validate dimensions

```python
for i in range(len(subs_list)):
    self.sum_subs.pop()
    cur_sym_dict = self.sum_sym_list.pop()
    assert len(cur_sym_dict) > 0, ... "Subscript hasn't been used in summation"
    ir_node.sym_dict = cur_sym_dict
self.sum_conds.pop()
ret_info.ir = ir_node
for subs in subs_list:
    assert self.check_sum_subs(subs, cur_sym_dict), ... "Subscript has inconsistent dimensions"
    del self.symtable[subs]
return ret_info
```

The loop removes every index pushed by this summation, so nested sums unwind correctly.
It then:

- stores the per-index map in `ir_node.sym_dict`;
- replaces the returned IR with the `SummationNode` (the body IR becomes its child);
- runs `check_sum_subs` for each index;
- deletes the temporary indices from `symtable`.

Important: the index dict is popped **before** `check_sum_subs`, but the dict is still
referenced by `cur_sym_dict` and copied onto the IR node.

### 2.6 `check_sum_subs`

`check_sum_subs` (`:1602`) is the dimension-consistency check. It receives one index
and the `{main_identifier: [subscripts]}` map collected for it.

```python
dim_set = set()
seq_cnt = 0
for k, v in sym_dict.items():
    cur_type = self.get_sym_type(k)
    for cur_index in range(len(v)):
        if v[cur_index] == subs:
            cur_dim = cur_type.get_dim_size(cur_index)
            if cur_type.is_sequence() and cur_index == 0:
                if cur_dim not in dim_set:
                    seq_cnt += 1
            dim_set.add(cur_dim)
if len(dim_set) > seq_cnt + 1 or seq_cnt > 1:
    valid = False
else:
    if len(dim_set) > 1:
        ... register the equality in same_dim_list ...
return valid
```

For each use of the index, it asks the base identifier's type for the size of the
dimension at that subscript position (`LaVarType.get_dim_size`,
`iheartla/la_parser/la_types.py:60`):

- sequence: position 0 -> `size`, position n -> element type dimension n-1;
- matrix: position 0 -> `rows`, position 1 -> `cols`;
- vector: position 0 -> `rows`.

So `dim_set` is the set of **dimension values** that the summed index maps to. A
dimension value is usually an integer, a symbolic name (`'n'`, `'m'`, `'n_i'`) or an
arithmetic string (`'p+k'`). The check uses Python set equality, i.e. textual/structural
equality of those values; it does **not** do symbolic algebra.

#### What "agree" means, and why there are two rules

If every use of the index yields the same value, the summation is valid and no runtime
check is needed. If the values differ, the summation is either rejected or accepted with
a **runtime** equality assertion:

1. `seq_cnt > 1` rejects the case where the index is the outer index of more than one
   sequence, and those sequences have different length expressions. A single loop
   cannot simultaneously run over two unrelated lengths.
2. `len(dim_set) > seq_cnt + 1` rejects the case where there are too many distinct
   dimension expressions for one loop index.

`seq_cnt` counts the distinct dimensions that come from the **outer position (position
0) of a sequence**. A sequence has a length, but that length often cannot be written as
a declared dimension of another tensor, so the checker tolerates one such extra
dimension and defers its equality to runtime.

Example from issue #104:

```
given
    A: ℝ^m          # vector of length m
    B_i: ℝ          # sequence of scalars; its length is only known at runtime
a = sum_i A_i B_i
```

- `A_i` uses a vector at position 0 -> dimension value `m`.
- `B_i` uses a sequence at position 0 -> dimension value `dim_0` (the generated
  sequence-length symbol).
- `dim_set = {'m', 'dim_0'}`, `seq_cnt = 1` (only `B` is a sequence).
- `2 <= seq_cnt + 1 = 2`, so it is accepted, and `same_dim_list` receives
  `{'m', 'dim_0'}`. The generated code then asserts `m == dim_0`.

Contrast the invalid case from the same issue:

```
given
    A: ℝ^(m×n)      # matrix, rows m, cols n
a = sum_i A_i,i
```

- `A_i,i` uses the matrix at positions 0 and 1 -> `m` and `n`.
- `seq_cnt = 0` (no sequence), `dim_set = {'m', 'n'}`.
- `2 > 0 + 1`, so it is rejected with "Subscript has inconsistent dimensions" unless
  `m` and `n` are the same symbol (i.e. the matrix is square).

If two sequences are involved, they must resolve to the same length symbol. Declaring
them with the same subscript letter (`A_i`, `B_i`) makes `sub_name_dict` give both the
same generated length dimension; declaring them with different subscript letters gives
two distinct sequence lengths (`seq_cnt = 2`) and is rejected.

#### What a ragged sequence is

In I❤️LA a **sequence** (`SequenceType`, `la_types.py:167`) is a runtime list-like
container, not a rectangular N-dimensional array. It is **ragged** (or jagged) when its
elements do not all have the same shape. Typical declarations are:

```
A_i ∈ ℝ^(n_i)          # A is a sequence of vectors; element i has length n_i
A_i ∈ ℝ^(n_i×m_i)      # A is a sequence of matrices with varying shapes
```

The type system still stores `A` as `SequenceType(size=..., element_type=...)`, but the
inner dimensions are symbolic/per-element (`n_i`, `m_i`). At runtime, element `i` can
have a different shape from element `i+1`; generated loops therefore use per-element
sizes such as `A[i-1].shape[...]` (or `len(A[i-1])`) instead of one fixed inner
dimension. A *rectangular* sequence has the same element shape everywhere, e.g.
`A_i ∈ ℝ^(n)` with a fixed `n`.

The tests in `test/test_python_subs.py:453-535` show ragged sequences of vectors and
matrices being summed. The `seq_cnt` rule is related to this, but it is worth being
precise: it does **not** let the summed index have two different lengths. It lets the
sequence's own length be one extra distinct dimension that may only be known at runtime,
and then emits an assertion that it matches the other uses. Ragged inner shapes (`n_i`)
are handled separately by the sequence indexing logic; the checker compares those
dimension values by name.

Some outcomes:

| Uses of index `i` | `dim_set` | `seq_cnt` | Result |
|---|---|---|---|
| vector `A_i` only (length `n`) | `{'n'}` | 0 | valid |
| vector `A_i` (length `m`) + sequence `B_i` (length `dim_0`) | `{'m','dim_0'}` | 1 | valid + runtime `m == dim_0` |
| matrix `A_i,i` with rows `m`, cols `n`, `m != n` | `{'m','n'}` | 0 | invalid |
| sequences `B_i` + `C_i` with two different length symbols | `{b,c}` | 2 | invalid |
| sequences `B_i` + `C_i` declared with the same subscript `i` | `{dim_0}` | 1 | valid |

If the accepted set has more than one dimension, it is recorded in
`ParamsData.same_dim_list` (`:1630`). `IRVisitor.get_dim_check_str`
(`iheartla/la_parser/ir_visitor.py:650`) later turns each set into pairwise equality
checks (`first == second`, ...), and `codegen_numpy.py:21` / the Eigen and MATLAB
counterparts emit those as `assert` statements in the generated function. This is why a
summation can compile successfully but still fail at runtime if the caller passes a
vector and a sequence whose lengths disagree.

### 2.7 Concrete trace: `y = sum_i A_i`

Assume:

```
y = sum_i A_i
where
    A: Vector(n)
    n: ℤ
```

1. `walk_Assignment` walks LHS `y` (no subscript), then the RHS.
2. `walk_Summation` pushes:
   - `sum_subs = ['i']`
   - `sum_sym_list = [{}]`
   - `sum_conds = [False]`
   - `symtable['i'] = ScalarType(is_int=True)`
3. `generate_var_name('sum')` returns `sum_0`.
4. The body `A_i` is walked by `walk_IdentifierSubscript`:
   - it resolves `A` to `VectorType(rows='n')`;
   - `update_sub_sym_lists('A', ['i'])` sets
     `sum_sym_list[0] = {'A': ['i']}`;
   - the result type is `A.element_type` (scalar);
   - the returned `NodeInfo.symbols` is `{'A_i'}`.
5. `walk_Summation` records `sum_0 -> scalar` in `symtable`, sets
   `ir_node.symbol = 'sum_0'`, `ir_node.symbols = {'A_i'}`, `ir_node.la_type = scalar`.
6. Pop: `sum_subs -> []`, `sum_sym_list -> []`, `ir_node.sym_dict = {'A': ['i']}`,
   `sum_conds -> []`.
7. `check_sum_subs('i', {'A': ['i']})`: dimension is `A.rows = 'n'`; one dimension, so
   valid. Then `del symtable['i']`.
8. `walk_Assignment` stores `y -> ScalarType` and
   `expr_dict['y'] = ['A_i', 'y']`.

Downstream, `visit_summation` in the NumPy generator uses `node.sym_dict` to choose the
loop bound and `node.symbol` (`sum_0`) as the accumulator (`codegen_numpy.py:548`).

### 2.8 Shape of the final IR

`SummationNode` fields after a typical walk:

| Field | Example for `sum_i A_i` |
|---|---|
| `sub` / `id` | `IdNode('i')` |
| `cond` | `None` (or the condition IR) |
| `enum_list` / `range` | `None` (or index list and range IR) |
| `exp` | `VectorIndexNode(A, i)` |
| `la_type` | scalar |
| `symbols` | `{'A_i'}` |
| `symbol` | `'sum_0'` |
| `content` | `'A_i'` |
| `sym_dict` | `{'A': ['i']}` |

### 2.9 Sharp edges

These are worth knowing because they make the function look more mysterious than it is:

- **Multi-index enumerated sums only keep one map.** `ir_node.sym_dict = cur_sym_dict`
  is executed once per index, so for `sum_(i,j in ...)` it ends up holding only the
  last-popped map. The final `check_sum_subs` loop also reuses that same
  `cur_sym_dict` for every index, so the validation of earlier indices is not really
  per-index. Code generation for the enum form does not use `sym_dict` (it uses
  `node.range`), which is why this has not broken normal output.
- **`sub_parse_info` is never assigned in the enum branch.** It is set only in the
  condition and plain branches. If an enum-form assertion fails, building the error
  message would hit an unbound local.
- **`same_dim_list[cur_index].union(dim_set)` does not assign its result.** `set.union`
  returns a new set; without assignment the existing set is not updated. The
  `found`/`break` loop is therefore mostly a no-op for merging dimensions.
- **`INSIDE_SUMMATION` and `is_inside_sum` are unused.** Do not rely on them.
- **The accumulator (`sum_0`) stays in `symtable`.** That is intentional (code
  generators look types up by that name), but it means `symtable` is not only
  user-visible symbols.
- **Index registration is temporary.** If any assertion throws while the index is in
  scope, the statement-level `push_environment`/`pop_environment` in `gen_block_node`
  restores the stacks (`:634-663`). Without that speculative retry machinery the state
  would leak.

---

## 3. Dictionaries owned by `TypeWalker`

All of these are initialised in `TypeWalker.__init__` (`:222-277`) and cleared in
`reset_state` (`:317-353`). A few of them are also deep-copied/restored by
`push_environment`/`pop_environment` for speculative statement ordering.

### 3.1 Quick reference

| Attribute | Key -> value | Main writers | Main readers |
|---|---|---|---|
| `symtable` | name -> `LaVarType` | params, assignments, local funcs, temporaries, `ret`, `sum_N` | everything; `get_sym_type` |
| `tmp_symtable` | name -> `LaVarType` | optimization params, integral variables | forwarded to `IRVisitor` |
| `name_cnt_dict` | base name -> last suffix | `generate_var_name` | `generate_var_name`, forwarded to `IRVisitor` |
| `local_func_dict` | function name -> `{param: type}` | pre-walk, `walk_LocalFunc` | `get_sym_type`, existence checks, function symbols |
| `func_data_dict` | function name -> `LocalFuncData` | `walk_Start`, `walk_LocalFunc` | `get_cur_param_data`, glossary, `IRVisitor` |
| `opt_dict` | generated key -> `ParamsData` | `walk_Optimize` | `get_cur_param_data`, existence checks, `IRVisitor` |
| `desc_dict` | symbol -> description | `walk_WhereCondition` | glossary JSON |
| `expr_dict` | LHS name -> symbols in its RHS | assignment, local func, optimize | glossary JSON (`EquationData`) |
| `lhs_sub_dict` | LHS subscript -> list of RHS index IR nodes | `walk_Assignment`, `walk_IdentifierSubscript` | `walk_Assignment` dimension inference |
| `dependency_dim_dict` | dimension symbol -> parse info | `walk_ArithFactor` | `extract_all_params` error reporting |
| `packages` | package name -> builtin function names | constant in `__init__` | `walk_Import` |

### 3.2 `symtable`

The central name -> type map (`:224`).

Writers:

- `walk_WhereCondition` / `handle_identifier` register parameters and their dimension
  symbols (`:848`, `:3661`; actual insertion at `:3722`);
- `walk_Assignment` registers the LHS type for simple names (`:1523`), and the inferred
  `VectorType` / `SequenceType` / `MatrixType` for indexed definitions
  (`:1462`, `:1488`, `:1497`);
- `walk_LocalFunc` registers the function type (`:1330`);
- `walk_Summation` inserts temporary indices (`:1545`, `:1555`, `:1572`), the generated
  accumulation symbol (`:1580`), and deletes the indices afterwards (`:1597`);
- `walk_Integral` inserts and deletes its integration variable (`:1716`, `:1727`);
- `walk_Optimize` merges the optimization scope into the main table (`:1670`);
- `gen_block_node` registers the synthesized `ret` symbol (`:698`, `:731`);
- `walk_Assignment` temporarily inserts LHS subscript letters as integer scalars
  (`:1371`) and removes them after the RHS (`:1508`).

Readers:

- `get_sym_type` (`:465`) and `is_sym_existed` (`:482`) are the normal lookup path;
- `check_sym_existence` (`:492`) enforces declaration/redeclaration rules;
- `walk_IdentifierAlone` / `walk_IdentifierSubscript` / `walk_Function` resolve names
  and element types;
- `gen_json_content` (`:299`) and code generators read it through the walker.

Scope:

- `get_cur_param_data` (`:279`) sets `main_param.symtable = self.symtable` for the main
  scope, so `ParamsData` dictionaries and `self.symtable` refer to the same object for
  the main block.
- Local functions get their own table in `func_data_dict[...].params_data.symtable`.
- Each optimization scope gets its own `ParamsData` in `opt_dict`.

### 3.3 `tmp_symtable`

Temporary symbols that must be visible to code generation but are not ordinary source
symbols (`:225`):

- optimization base variables (`walk_Optimize`, `:1666`);
- integral variables (`walk_Integral`, `:1717`).

It is not consulted by `TypeWalker.get_sym_type`. Instead it is passed to the code
generation visitor in `IRVisitor.init_type` (`ir_visitor.py:269`) and read by
`IRVisitor.get_sym_type` when `enable_tmp_sym` is true (`ir_visitor.py:176-190`).

### 3.4 `name_cnt_dict`

Used only by `generate_var_name` (`:392`). It maps a base name such as `"sum"`, `"dim"`,
`"opt_key"`, `"tuple"`, or a full pattern like `"Aii"` to the last suffix index that was
used. The function increments until it finds a name not already present in
`symtable`: `sum_0`, `sum_1`, ...

The same dictionary is forwarded to `IRVisitor` (`ir_visitor.py:273`), whose own
`generate_var_name` (`ir_visitor.py:203`) continues the same counter. This prevents the
walker and the target code generator from generating colliding temporary names.

### 3.5 `local_func_dict`

Maps a local function name to a plain `{parameter_name: LaVarType}` dictionary
(`:265`).

- In the **pre-walk**, `walk_Start` creates an empty dict per local function and fills
  it from the parameter definitions (`:583`, `:595`).
- In the **full walk**, `walk_LocalFunc` replaces it with an alias of
  `func_data_dict[name].params_data.symtable` (`:1300`), so the two views share the
  same dict.

It is the first place `get_sym_type` looks when `local_func_parsing` is true
(`:474`), and the existence checks use it the same way (`:485`, `:503`, `:514`).
`get_func_symbols` also inspects it to discover function-valued parameters (`:366`).

### 3.6 `func_data_dict`

Maps a local function name to a `LocalFuncData` (`:270`), which owns the function name
and a `ParamsData` (`iheartla/la_parser/la_data.py:3`).

- Created in the pre-walk at `:584`.
- `walk_LocalFunc` writes the ordered parameter names into
  `params_data.parameters` (`:1326`).
- `get_cur_param_data` returns `params_data` while parsing that function (`:282`), so
  the `ParamsData` dimension dictionaries are function-local.
- Consumed by `gen_json_content` (`:163`) and `IRVisitor.init_type`
  (`ir_visitor.py:270`).

### 3.7 `opt_dict`

Maps a generated optimization key (`opt_key_0`, ...) to a `ParamsData` object
(`:269`).

- `walk_Optimize` allocates an entry (`:1639`) and writes the optimization variables
  into it through `get_cur_param_data()` while `visiting_opt` is true.
- `copy_data_to_opt` (`:295`) merges the main symbol table into every optimization
  `ParamsData` so free symbols remain visible.
- `get_cur_param_data` selects it while `visiting_opt` (`:286`).
- `check_sym_existence` consults it for the current key (`:506`, `:519`).
- Forwarded to `IRVisitor` (`ir_visitor.py:281`).

### 3.8 `desc_dict`

Maps a symbol (parameter/definition id) to the description text written after it in a
`where`/`given` block (`:272`).

- Written only in `walk_WhereCondition`: `self.desc_dict[id0_info.ir.get_main_id()] =
  node.desc` (`:868`).
- Read by `EquationData.gen_json_content` to attach `"desc"` fields to parameters,
  definitions, local functions, optimized variables, and imported symbols
  (`:118-176`).
- It is **not** part of `push_environment`/`pop_environment`, so it is not rolled back
  by speculative statement retries.

### 3.9 `expr_dict`

Maps a defined name to the list of symbols appearing in its defining expression, with
the name itself appended (`:277`).

- assignment: `expr_dict[lhs] = list(rhs_symbols) + [lhs]` (`:1525`);
- local function: `expr_dict[name] = list(body_symbols) + [name]` (`:1332`);
- optimization: one entry per optimization base variable, containing the objective's
  symbols (`:1698`).

`gen_json_content` copies it into `EquationData`, whose constructor strips subscripts
(`:56-61`, `:60`). Like `desc_dict`, it is not saved/restored by
`push_environment`/`pop_environment`.

### 3.10 `lhs_sub_dict`

Temporary map used only while walking an assignment whose LHS has subscripts. It maps
an LHS subscript letter to the list of RHS IR index nodes that use that same letter
(`:252`).

1. `walk_Assignment` sees `LHS_...` with subscripts, appends each subscript to
   `lhs_subs`, initializes `lhs_sub_dict[sub_sym] = []`, and temporarily inserts the
   subscript into `symtable` (`:1365-1372`).
2. Every RHS indexed identifier calls `ir_node.process_subs_dict(self.lhs_sub_dict)`
   (`:2011`, `:2429`, `:2481`, `:2510`, `:2527`). `process_subs_dict`
   (`ir.py:853`) appends that IR node to the list for each matching subscript.
3. After the RHS is walked, `walk_Assignment` uses those RHS nodes to infer the
   dimension of the newly defined symbol (`:1446`, `:1466`).
4. The map is handed to the `AssignNode` and reset (`:1509-1513`).

`lhs_sub_dict` is the assignment-time analogue of `sum_sym_list`; the difference is
that it is reset per assignment rather than stacked, and it holds IR nodes rather than
subscript-name lists.

### 3.11 `dependency_dim_dict`

Maps a dimension symbol discovered while walking a parameter's dimension expression to
its parse info (`:259`).

- Written in `walk_ArithFactor` via `add_sym_info` (`:3310-3311`).
- At the end of `extract_all_params`, every recorded symbol must exist in `symtable`;
  otherwise the recorded parse info is used to raise "Symbol ... not defined"
  (`:793-795`).

### 3.12 `packages`

A constant dictionary mapping a package name to its builtin function names (`:237`):
`trigonometry` and `linearalgebra`. `walk_Import` uses it to validate imported/builtin
function names. It is not mutated per compilation; it is listed here only because it is
a dictionary on the instance.

### 3.13 The `ParamsData` dictionaries

`TypeWalker` keeps one `ParamsData` for the main where/given block (`self.main_param`,
`:274`), one per local function (`func_data_dict[name].params_data`), and one per
optimization scope (`opt_dict[key]`). `get_cur_param_data` (`:279`) selects the active
one. `ParamsData` (`iheartla/la_parser/la_data.py:10`) owns these dictionaries:

| Field | Meaning | Main writers |
|---|---|---|
| `symtable` | parameter-only (or function/opt-scope) name -> type | `handle_identifier`; for the main block it is the same object as `TypeWalker.symtable` |
| `dim_dict` | dimension symbol -> `{target_name: position}` | `update_dim_dict`, called from `walk_WhereCondition` and `handle_identifier` |
| `seq_dim_dict` | like `dim_dict` but for dimension symbols in `dim_seq_set` (ragged/sequence dimensions) | `update_dim_dict` |
| `dim_seq_set` | set of symbols that are sequences of dimensions | `handle_identifier` (`:3694`, `:3708`, `:3721`) |
| `subscripts` | subscript letter -> list of parameter ids using it (`w_i`, `h_i`) | `handle_identifier` (`:3675-3681`) |
| `sub_name_dict` | subscript letter -> generated dimension variable (`dim_0`, ...) | `handle_identifier` (`:3673`) |
| `ids_dict` | textual identifier (`A_i`, `M_i,j`) -> `Identifier(main_id, subs)` | `walk_IdentifierSubscript` (`:2412`, `:2548`) |
| `same_dim_list` | list of dimension-symbol sets that must be equal | `check_sum_subs` (`:1630`); code generators emit checks |
| `arith_dim_list` | dimensions that are arithmetic expressions rather than simple symbols | `walk_WhereCondition` (`:890`, `:903`, `:918`) |
| `parameters` | ordered parameter names | `walk_WhereCondition` (`update_parameters`), `walk_LocalFunc` (`:1326`) |

`dim_dict` and `update_dim_dict` deserve a note: the position convention is
`0 = size/rows` and `1 = cols` (or the first inner dimension), `2 = ...` for deeper
matrix positions. This is why `walk_WhereCondition` calls `update_dim_dict(id1, name, 0)`
for a vector size but `update_dim_dict(id2, name, 1)` / `2` for matrix columns
(`:886-916`).

`ids_dict` is what makes the name helpers work uniformly for plain and unicode
subscripts: `contain_subscript`, `get_id_and_subs`, and `get_main_id`
(`:3639-3658`) first look the full textual identifier up in `ids_dict`, and only fall
back to splitting on `_`.

---

## 4. How the pieces cooperate during a summation

A compact view of one iteration of `walk_Summation`:

```
push index i
  sum_subs      += ['i']
  sum_sym_list  += [{}]
  sum_conds     += [False|True]
  symtable['i']  = ScalarType(int)

walk body
  any A_i
    -> walk_IdentifierSubscript
    -> update_sub_sym_lists('A', ['i'])
    -> sum_sym_list[k]['A'] = ['i']

pop index i
  sum_subs.pop()
  cur = sum_sym_list.pop()
  ir_node.sym_dict = cur
  check_sum_subs('i', cur)
  del symtable['i']

result
  ir_node.la_type = body type
  ir_node.symbol  = 'sum_0'
  ir_node.symbols = body symbols
```

So the essential contract is:

- `sum_subs` says which indices are currently in scope;
- `sum_sym_list` records, per index, which tensor dimensions that index indexes;
- `symtable` temporarily makes the index a valid integer;
- `check_sum_subs` validates dimension agreement;
- `ir_node.sym_dict` preserves that information for code generation;
- `ir_node.symbol` / `symtable[sum_N]` provide the accumulator.

## 5. Debugging tips

- To see the stacks at runtime, set `DEBUG_MODE = True` in
  `iheartla/la_tools/la_helper.py` and read the existing
  `self.logger.debug("cur sum_subs:...")` / `"new sum_subs:..."` messages at `:1529`
  and `:1574`.
- To see the dictionary state after the walk, the JSON glossary path exercises
  `symtable`, `parameters`, `lhs_list`, `func_data_dict`, `opt_syms`, `desc_dict`,
  `expr_dict`, and `import_module_list` (`gen_json_content`, `:299`).
- `IRVisitor.init_type` (`ir_visitor.py:265`) shows exactly which dictionaries are
  shared with code generation: `main_param`, `tmp_symtable`, `func_data_dict`,
  `name_cnt_dict`, `local_func_dict`, `opt_dict`, `used_params`, `opt_syms`.
