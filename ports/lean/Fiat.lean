import Fiat.Ids
import Fiat.Token
import Fiat.Error
import Fiat.World
import Fiat.Lexer
import Fiat.Pattern
import Fiat.Eval
import Fiat.Shapes
import Fiat.Settle
import Fiat.Parser
import Fiat.Loader
import Fiat.Unit
import Fiat.Engine
import Fiat.Sha256
import Fiat.Model
import Fiat.Built
import Fiat.Codegen
import Fiat.GenRun
import Fiat.Query
import Fiat.RuleDb
import Fiat.Encoder
import Fiat.Ieee754
import Fiat.Meanings
import Fiat.Simulate
import Fiat.Smt
import Fiat.Function
import Fiat.Meaning

/-!
Fiat engine in Lean 4: a port of `seed/fiat0.c` (SPEC.md sections 1-6, 10.2, 12 and 15).

Layer: port L0 (tokens) to L5 (meanings), see `docs/PORTS.md`. Invariants: output is
byte-identical to `build/fiat0`; every value is a wrapping `Int64`; no hash-map iteration
order reaches output; every file read goes through one injectable `Reader`; user errors
are `Error` values.

Load, link and run are separate: `parseProgram` (or `loadProgram` and `linkWorld`) builds
the model, `runProgram` / `settleProgram` settles it, `assemble` does both.

Modules, in pipeline order:

| module | what |
|---|---|
| `Fiat.Ids` | typed arena ids (`SymId`, `NodeId`, `RuleId`, `ShapeId`, `MeaningId`) |
| `Fiat.Token`, `Fiat.Lexer` | SPEC 2 tokens, operators, locations; one line to tokens |
| `Fiat.Error` | diagnostics and fatal errors (`fiat: ...`) |
| `Fiat.World` | the model's data, settling state, `Trace` hook, `EngineM` |
| `Fiat.Pattern` | captures, matching, instantiation |
| `Fiat.Eval` | expressions, names and ghosts |
| `Fiat.Shapes` | shape windows (with per-window line cache and first-word skip) |
| `Fiat.Settle` | statements, rules, shapes, rounds, overlay linking |
| `Fiat.Parser` | lines to nodes, rules and shapes |
| `Fiat.Loader`, `Fiat.Unit` | files, includes, meanings and declarations; `use` units |
| `Fiat.Engine` | `loadProgram`, `linkWorld`, `parseProgram`, `settleProgram`, `runProgram`, `appendSource`, `assemble` |
| `Fiat.Sha256`, `Fiat.Model` | SHA-256, canonical model dump (`fiat-model 2`, L1) |
| `Fiat.Built`, `Fiat.Codegen`, `Fiat.GenRun` | generated Lean 4 models and runner (L4) |
| `Fiat.Query` | queries (L3, `docs/QUERY.md`): expansion trees, single-statement encode, rule lookup |
| `Fiat.RuleDb` | rule database (L3, `docs/RULEDB.md`): register classes, learned encoding forms |
| `Fiat.Encoder` | standalone Lean 4 encoders generated from a rule database (L4, `docs/ENCODERS.md`) |
| `Fiat.Ieee754`, `Fiat.Meanings`, `Fiat.Simulate`, `Fiat.Smt` | meanings read, bound, simulated and exported to SMT-LIB2 (L5, `docs/SIMULATE.md`) |
| `Fiat.Function`, `Fiat.Meaning` | standalone `.meaning` evaluator (`--eval-meaning`) and structured Meaning builder API |

Where `fiat0.c`'s functions went:

| fiat0 | here |
|---|---|
| `lex` | `lexLine` (`Fiat.Lexer`) |
| `load` | `loadWith`, `load` (`Fiat.Loader`, `Fiat.Unit`) |
| `parse`, `pattern` | `parseLines`, `parseRule`, `parseShape`, `parsePattern` (`Fiat.Parser`) |
| `match`, `inst` | `matchPattern`, `inst` (`Fiat.Pattern`) |
| `eval`, `atom`, `binary` | `evalToks`, `evalAtom`, `evalAtomName`, `evalBinary` (`Fiat.Eval`) |
| `window`, `fit`, `allowed` | `window`, `fitShape`, `shapeAllowed` (`Fiat.Shapes`) |
| `apply_shape`, `run`, `exec`, `apply`, `set_ghost` | `applyShape`, `runItems`, `execNode`, `applyRule`, `setGhost` (`Fiat.Settle`) |
| `settle_nodes` | `settle`, `roundOnce`, `noteChanges` (`Fiat.Settle`) |
| `load_unit` | `loadUnit` (`Fiat.Unit`) |
| `die`, `ERR` | `Error.mkFatal`, `World.addErr` (`Fiat.Error`, `Fiat.World`) |
-/
