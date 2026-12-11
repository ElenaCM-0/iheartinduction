# Prewalk in I❤️LA (`iheartinduction`) — detailed explanation

This document explains what **prewalk** is in this codebase, why it exists, what data structures it fills, where those structures are used, and how it fits into the compile pipeline.

## Short answer (for the quick case)

- **What it is:** a first pass of `TypeWalker` over the parsed AST (root `Start` node) executed with `walk(..., pre_walk=True)`. It is triggered by `walk_Start` setting `self.pre_walk = True` when the `pre_walk` kwarg is present.
- **Where it happens:** typically via `get_start_node(model)` in `iheartla/la_parser/parser.py`, which calls `type_walker.walk(model, pre_walk=True)`.
- **Why it exists:** to (1) gather metadata needed **before** the “real” semantic walk—especially **directives/imports**, **parameter blocks** layout context, **left-hand side names**, **local function signatures**, and raw RHS text—so the system can **patch the grammar / reparsing strategy** and then do a full walk to build types/IR/code. It also runs part of parameter extraction early in a controlled way.
- **Key rule:** prewalk is done on an AST node tree (from `tatsu.parse` / model parse), **not** on the compiled grammar model object. Calling `walker.walk(compiled_model, pre_walk=True)` leads to dispatcher fallthrough into `walk_Node` (no kwargs) and the observed `TypeError` about `pre_walk`.

---

## Call chain (end-to-end)

### 1) Public compile paths

- `compile_la_content(...)` in `iheartla/la_parser/parser.py`:
  1. Gets a default parser (`get_default_parser()`), parses `la_content` into `model` (`parser.parse(la_content, parseinfo=True)`).
  2. Calls `get_start_node(model)` → does the **prewalk** walk: `TypeWalker.walk(model, pre_walk=True)`, returns `(type_walker, start_node)`.
  3. If the prewalked `start_node` contains **dependent module directives** (`Import`/module deps discovered via `start_node.get_module_directives()` / related logic in `parse_ir_node`), it may go down a path that reparses with patched grammar (see below). Otherwise it often proceeds to `parse_ir_node(..., start_node=start_node, type_walker=type_walker, parser_type=...)` to perform the main walk.

- `parse_ir_node(...)` in `iheartla/la_parser/parser.py`:
  - If `start_node is None`, calls `get_start_node(model)` (prewalk).
  - Inspects directives on `start_node` (e.g. `start_node.directives`, module/package directives) to build `extra_dict` entries (`ids`, `funcs`, `pkg`) used to **patch** the default grammar/parser via `ParserManager` (`generate_new_parser_files`, then `get_compiled_parser(..., parse_key, extra_dict=extra_dict)`).
  - If dependent modules are involved, it may load/import related `.ihla` content and recurse/adjust flow.
  - After preparing patched parsing context, it resets walker state with `type_walker.reset_state(content)` and performs the **main (non-prewalk) walk**: `start_node = type_walker.walk(model)` (no `pre_walk` kwarg). Then codegen runs over `start_node`/IR via `walk_model(...)`.

### 2) Direct helper

- `get_start_node(model)` (`parser.py`):
  ```text
  type_walker = get_type_walker()
  start_node = type_walker.walk(model, pre_walk=True)
  return type_walker, start_node
  ```
  So the prewalk is always the first structured traversal of the AST root through `TypeWalker.walk_Start` with `pre_walk=True`.


---

## Inside `TypeWalker` (`iheartla/la_parser/type_walker.py`)

### Constructor / relevant state

`TypeWalker(NodeWalker)` initializes (among others):

- Symbol/type state: `symtable`, `tmp_symtable`, `parameters`, `opt_dict`, `func_data_dict`, `desc_dict`, `expr_dict`, `opt_syms`, `used_params`, …
- Tracking for sums/LHS: `sum_subs`, `sum_sym_list`, `lhs_subs`, `lhs_list`, `lhs_sym_list`, `multi_lhs_list`, `sum_conds`, …
- Local functions: `local_func_syms`, `local_func_pars`, `local_func_name`, `local_func_dict`, `local_func_parsing`, `func_data_dict`.
- Import/deps: `import_module_list`, `dependency_set`, `dependency_dim_dict`.
- Control: `pre_walk` (bool), `is_param_block`, `visiting_opt`, …
- Output plumbing: `ret_symbol`, `is_generate_ret`, `rhs_raw_str_list`, `la_content`.

`reset_state(la_content='')` clears most of these (see implementation around lines ~400–490 in `type_walker.py`). `reset()` calls `reset_state()`.

### `walk_Start(self, node, **kwargs)`

Core behavior (simplified):

1. `self.main_param.symtable = self.symtable`
2. `self.pre_walk = True if 'pre_walk' in kwargs else False`
3. Calls `self.visualizer.visualize(node)`.
4. Creates `ir_node = StartNode(parse_info=node.parseinfo)`.
5. Splits `node.vblock` entries:
   - Collects all `ParamsBlock` nodes into `raw_param_list` (and records RHS/raw strings context as code does).
   - For `Import` nodes: walks them (`self.walk(vblock, **kwargs)`) and appends `directive_node` into `ir_node.directives` and `vblock_list`.
   - For `ParamsBlock`: extracts parameter IR via `extract_all_params(raw_param_list)` (done in a structured way) and uses the corresponding `vblock_info`.
   - For other blocks: does `vblock_info = self.walk(vblock, **kwargs)` (so in prewalk this still walks those vblocks per the code path shown in the file comments/behavior in that region).
6. Builds/accumulates `vblock_list`, detects assignments/local functions in the walked/collected info to update:
   - `lhs_list`, `multi_lhs_list` (from assignment LHS identifiers/subscripts),
   - `rhs_raw_str_list` (raw text snippets for RHS tracking),
   - for `LocalFunc`: registers `func_sym` in `local_func_dict`/`func_data_dict`/`local_func_syms`, and **in prewalk** temporarily sets `local_func_parsing=True`, walks parameter definitions to populate the local function parameter type dict, then clears that state.
7. Calls `ir_node.get_block_list()` to split into params/stat/index lists (notes in comments mention `Induction` may end up treated specially depending on structure).
8. **If `self.pre_walk`:** returns `ir_node` immediately (after this “first pass” collection). No full `gen_block_node` execution in the sense of the main statement typing/IR expansion pipeline described by the non-prewalk path except what was done above.
9. **If not prewalk:** calls `gen_block_node(stat_list, index_list, ir_node, **kwargs)` to perform the main statement processing (with `def_use_mode` ordering/retries logic in that method), sets `ret_symbol` / generates return handling, sets `main_param`, returns `ir_node`.

### Parameter extraction: `extract_all_params` / `walk_ParamsBlock` / `walk_WhereConditions` / `walk_WhereCondition`

- `extract_all_params(raw_param_list, **kwargs)` is used heavily in prewalk/start handling to process `where`/given parameter blocks into IR parameter nodes.
- It sets `self.is_param_block = True`, clears `dependency_set`, collects all condition entries from raw blocks, partitions them (scalars/sets handled early, matrices/vectors, functions) to walk in an order that respects dependencies in practice, fills `self.parameters[...]`, then for each walked condition calls logic that:
  - walks type nodes (`walk_MatrixType`, `walk_VectorType`, `walk_ScalarType`, `walk_SetType`, `walk_FunctionType`),
  - records descriptions into `desc_dict` when present,
  - calls `handle_identifier(...)` / updates symbol tables and parameter slots via `update_parameters(...)`,
  - tracks dimension dependencies (`dependency_set`, `dependency_dim_dict`, dynamic dims).
- This is why prewalk is the moment when **parameter declarations are registered** into `symtable`/`parameters` structures used later.

### `gen_block_node` (main pass)

When `pre_walk` is False, `walk_Start` uses `gen_block_node`:

- In `def_use_mode` (default True in practice): it tries to order statement parsing by attempting walks, using `push_environment()` / `pop_environment()` to backtrack on `AssertionError` (dependency/order issues), records successful `ir_node.vblock[...]` assignments and appends IR statements to `block_node.stmts`. It also sets return symbol behavior for the last statement when appropriate (`SET_RET_SYMBOL`, or synthesizes `ret`).
- In non-`def_use_mode`: walks statements in order and appends results.
- Sets `ir_node.stat = block_node`.

So the “heavy” typing/IR building of statement bodies is primarily done in the **non-prewalk** pass (after metadata and parser patching decisions informed by prewalk).

---

## What prewalk produces / fills (concrete structures)

From `walk_Start` and the parameter/locals handling, prewalk is responsible for populating or preparing:

1. **`StartNode` / directive/IR skeleton context**
   - Creates `StartNode(parse_info=...)`.
   - Walks and collects `Import` directive nodes into `ir_node.directives` (and into `vblock_list`) during the start traversal.
   - Returns the `StartNode` early when `pre_walk` is true (so callers like `get_start_node` receive this node for inspection).

2. **Parameter blocks (`ParamsBlock`) / where-given metadata**
   - Identifies all `ParamsBlock` vblocks and runs `extract_all_params(...)`.
   - This populates:
     - `self.parameters` entries (via `update_parameters`) and related `ParamsData` state on the walker/main param objects.
     - `self.symtable` entries for declared parameters (and dimension/index symbols in many cases).
     - `self.desc_dict` entries when descriptions are present.
     - Dependency tracking: `dependency_set`, `dependency_dim_dict`, and related dimension lists used by parameter typing.
   - The returned IR for param blocks is attached into the start/vblock structure as built during this phase.

3. **LHS / identifier lists (collected during the prewalk scan)**
   - When walking vblocks in prewalk, code inspects assignment-like structures in the collected `vblock_info` to append to:
     - `self.lhs_list`
     - `self.multi_lhs_list` (when a main id has length > 1 in the tested condition)
   - Also appends raw RHS text into `self.rhs_raw_str_list` for various statement forms (assignments, local funcs, others) to support later analysis (e.g. function symbol discovery patterns in `get_func_symbols()`).

4. **Local function metadata (first pass)**
   - For `LocalFunc` nodes found in the prewalk pass:
     - Registers names into `self.local_func_dict[func_sym] = {}`, `self.func_data_dict[func_sym] = LocalFuncData(name=func_sym)`, `self.local_func_syms.append(func_sym)`.
     - In prewalk, sets `self.local_func_parsing = True`, sets `self.local_func_name = func_sym`, marks param-block context, walks each parameter definition (`par_def`) via `self.walk(par_def, **kwargs)`, merges `par_type.get_type_dict()` into `local_func_dict[func_sym]`, then resets flags. This gives **local function parameter signatures/types early**.
   - Also adds raw RHS text for local func expressions into `rhs_raw_str_list`.

5. **State flags set on the walker**
   - `self.pre_walk` is set True/False per the kwarg in `walk_Start`.
   - Parameter parsing context (`is_param_block`) is managed during extraction/walking of param blocks.

---

## Why prewalk is necessary

1. **Grammar patching depends on discovered identifiers/functions/packages (two-pass parse strategy)**
   - `parser.parse_ir_node` uses the prewalked `StartNode` to read directives and to infer:
     - `extra_dict['ids']` (multi-word identifiers collected from param blocks / relevant places),
     - `extra_dict['funcs']` (function names discovered via `TypeWalker.get_func_symbols()` using `rhs_raw_str_list`, `symtable`, local func data),
     - `extra_dict['pkg']` (package symbols from directives like `start_node.get_package_dict()` / module directives).
   - These are passed into `ParserManager.generate_new_parser_files` / patched parser creation so the **second parse** (the main parse used to build the full AST for codegen) accepts user-defined multi-word ids, local/declared function forms, and package tokens. This is a core reason the codebase does a pre pass: you cannot reliably know all those injection points until you have walked once in a metadata-gathering mode.

2. **Directives/modules must be known before final parsing/codegen decisions**
   - `Import` / module directives are walked/recorded in the prewalk/start phase context (and `start_node.directives` / `get_module_directives()` is consulted). If dependent modules exist, `parse_ir_node` may load and merge information from other `.ihla` files, which affects parsing and symbol resolution.

3. **Parameter and local-function signatures should exist before full statement typing**
   - Walking param blocks in prewalk registers parameter symbols, types, dimensions, and descriptions into `symtable` and `parameters`. Local function parameter dicts are filled early. The main walk (`gen_block_node`, non-prewalk) then types statements assuming these declarations are known (and uses `def_use_mode` ordering with env save/restore).

4. **Avoid doing expensive/ordering-sensitive full typing twice without guidance**
   - The full walk can be order-dependent in `def_use_mode` (tries statements, pushes/pops environments on assertion failures). Prewalk collects “outline” facts (LHS names, raw RHS strings, local func heads, params, imports) that help the compiler choose parser patches and set up the environment before committing to the main typed traversal.

---

## Where the created structures are used

- **`StartNode` returned by prewalk (`get_start_node`)**
  - Inspected by `parse_ir_node` to read directives, module dependencies, package dicts, etc., to compute `extra_dict` and decide whether to reparsing with patched grammar or to continue.
  - Used as input context for subsequent walks when the same AST/model flow is continued (the code passes `start_node`, `type_walker` into `parse_ir_node` in some branches).

- **`type_walker.symtable`, `type_walker.parameters`, `type_walker.desc_dict`**
  - Populated during prewalk (param extraction, identifier handling). Used during the main non-prewalk walk in `gen_block_node` and throughout expression/type checking (lookups, dimension rules, glossary/JSON generation later via `gen_json_content()`).

- **`type_walker.lhs_list`, `type_walker.multi_lhs_list`, `type_walker.rhs_raw_str_list`**
  - `lhs_list` influences later logic (e.g. whether a synthesized `ret` should be considered in some cases; also used when building equation/glossary data).  
  - `rhs_raw_str_list` is consumed by `get_func_symbols()` to find function-like usages in RHS text (regex patterns) and to merge in local function symbols; results feed into `extra_dict['funcs']` for grammar patching.

- **`type_walker.local_func_dict`, `type_walker.func_data_dict`, `type_walker.local_func_syms`**
  - `local_func_dict` stores parameter type dicts discovered in prewalk (and may be extended/used later).  
  - `func_data_dict` (with `LocalFuncData`) is used for local function handling and appears in equation data / codegen contexts.  
  - `local_func_syms` contribute to function symbol extraction (`get_func_symbols()` returns entries marking local functions).

- **`type_walker.import_module_list`, directive IR on `StartNode`**
  - Used for module/dependency handling and for code generation/import emission in targets that support it.

- **Parser patching inputs (`extra_dict`)**
  - Built in `parse_ir_node` using prewalk results (`get_func_symbols()`, ids gathered from param-related structures, package dict from `start_node`). Then:
    - `ParserManager.generate_new_parser_files(extra_dict, parse_key)` produces a patched parser variant,
    - `get_compiled_parser(_grammar_content, parse_key, extra_dict)` loads it,
    - the code reparses/continues with that parser so the AST matches extended identifiers/functions/packages.

- **`EquationData` / JSON**
  - Later, `type_walker.gen_json_content()` and `compile_la_content(..., get_json=True, ...)` use the populated walker state (symtable, params, lhs, func data, expr dict, etc.) to build glossary/equation metadata.

---

## How `pre_walk` is passed and checked

- Set in `walk_Start`: `self.pre_walk = True if 'pre_walk' in kwargs else False` (so any truthy presence in kwargs enables it; typical call uses `pre_walk=True`).
- Checked in:
  - `walk_Start`: to decide whether to return early (`return ir_node`) after prepass collection, and to gate parts of assignment/local-func analysis and the final `gen_block_node` call.
  - `extract_all_params`: to skip some post-check assertions in certain cases? (code shows `if not self.pre_walk: ... assert ...` in that area).
  - Other methods may also branch on `self.pre_walk` / `self.is_param_block` depending on context (parameter parsing mode).

---

## Common pitfalls (important)

1. **Do not call `walker.walk()` on the compiled grammar/model object with `pre_walk=True` expecting AST walking.**  
   TatSu’s walker dispatches by node/rule names on AST nodes. The grammar model is not the parsed AST; dispatch falls back to `walk_Node` / `walk_object`, causing errors like the reported: `walk_Node` takes only `(self, node)` and does not accept `pre_walk`.

2. **Correct pattern (matches `parser.get_start_node`):**
   - Build parser/model: `model = tatsu.compile(LA, asmodel=True)` (or use existing parser flow).
   - Parse AST: `ast = model.parse(source, parseinfo=True)`.
   - Prewalk: `start_node = type_walker.walk(ast, pre_walk=True)` (or call `get_start_node` after setting up content expectations as in pipeline).
   - Then run the main walk: `type_walker.reset_state(source)` (if needed) and `start_node2 = type_walker.walk(ast)` (or continue using the pipeline in `parse_ir_node` which does `reset_state` + `walk(model)` with patched parser context).

3. **Prewalk is not “skip all semantic work”**: it does real work (walks param blocks, walks import nodes, walks local func param defs, collects LHS/RHS metadata). It is a *selective first pass* that gathers facts and prepares structures before the full typed statement pass and before grammar reparsing.

4. **`DEBUG_PARSER` and parser files:** grammar changes require regenerating `la_local_parsers/*` (see repo notes). Prewalk/parse flow assumes the parser setup used by `ParserManager` is consistent with current grammar state.

---

## Minimal conceptual diagram

```text
source (.ihla)
  -> parse (init/default parser context) => AST/model root (Start)
       -> TypeWalker.walk(AST_root, pre_walk=True)   [prewalk]
            - set pre_walk=True in walk_Start
            - walk Imports, extract params, scan vblocks for LHS/local-func heads
            - fill symtable/parameters/desc_dict/local_func_* / rhs_raw_str_list / lhs_list ...
            - return StartNode (early)
       -> inspect StartNode + get_func_symbols() => extra_dict {ids, funcs, pkg}
       -> patch/regenerate parser (ParserManager) => reparsed AST (as needed)
       -> TypeWalker.reset_state(source); walk(AST_root)  [main pass, pre_walk False]
            - gen_block_node: type statements (def_use_mode), build IR, set ret
       -> codegen from IR + walker state => outputs
```

---

## References (files/locations)

- `iheartla/la_parser/parser.py`: `get_start_node`, `parse_ir_node`, `compile_la_content`, `walk_model`, `ParserManager` usage.
- `iheartla/la_parser/type_walker.py`: `TypeWalker.__init__`, `reset_state`, `walk_Start`, `extract_all_params`, `walk_ParamsBlock`, `walk_WhereConditions`, `walk_WhereCondition`, `gen_block_node`, `get_func_symbols`, `walk_Node`/`walk_object`.
- `iheartla/la_tools/parser_manager.py`: grammar patching (`generate_new_parser_files`, `gen_parser_code`) driven by `extra_dict`.
