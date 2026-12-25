import Lake
open Lake DSL

package «fiat» where
  version := v!"0.1.0"

target compile_shim.o pkg : System.FilePath := do
  let oFile := pkg.buildDir / "c" / "compile_shim.o"
  let srcJob ← inputTextFile <| pkg.dir / "c" / "compile_shim.c"
  let weakArgs := #["-I", (← getLeanIncludeDir).toString]
  buildO oFile srcJob weakArgs #["-fPIC", "-O2"] "cc" getLeanTrace

extern_lib libcompile_shim pkg := do
  let name := nameToStaticLib "compile_shim"
  let shimO ← compile_shim.o.fetch
  buildStaticLib (pkg.staticLibDir / name) #[shimO]

lean_lib «Fiat» where

@[default_target]
lean_exe «fiat-lean» where
  root := `Main
