/-
Declaration dump for tools/release_check.py decls. Run by the release check as

  lean --run tools/lean/DeclsDump.lean --path P1:P2 --modules M1,M2,...

with the toolchain's own `lean` and no project directory on LEAN_PATH. The modules are loaded as data from
their built .olean files (nothing in them is run), and every constant declared in one of them is printed as
one tab-separated line:

  DECL  name  kind  module  type  value-hash

`type` is the elaborated type, printed in full (`variable`s, `open`, notation and macros are already
expanded), and `value-hash` is a hash of the elaborated value for definitions, instances and other
non-theorems (theorem proofs may change between versions; their statements may not). Names that Lean
generates (match_1, proof_1, eq_1, recursors, below, brecOn, ...) are left out. A private declaration is
printed under its user-facing name with the prefix `private `.
-/
import Lean
open Lean

def kindOf : ConstantInfo → String
  | .axiomInfo _ => "axiom" | .defnInfo _ => "def" | .thmInfo _ => "theorem" | .opaqueInfo _ => "opaque"
  | .ctorInfo _ => "constructor" | .recInfo _ => "recursor" | .inductInfo _ => "inductive" | .quotInfo _ => "quot"

def generatedSuffixes : List String :=
  ["below", "brecOn", "binductionOn", "ibelow", "casesOn", "recOn", "rec", "noConfusion", "noConfusionType",
   "sizeOf_spec", "injEq", "inj", "ctorIdx", "toCtorIdx", "ofNat_toCtorIdx", "eq_def", "induct", "mutual_induct",
   "fun_cases", "eq_unfold", "unfold"]

def numbered (s pre : String) : Bool :=
  s.startsWith pre && (s.drop pre.length).all fun c => c.isDigit || c == '_'

/-- Names Lean generates: a part that starts with `_` or is a number, a part like match_1, proof_2, eq_3,
omega_1 or fun_1 anywhere in the name, or a generated last part (recursors, below, brecOn, equations ...). -/
def isGenerated (n : Name) : Bool :=
  n.components.any (fun c => match c with
    | .str _ s => s.startsWith "_" || ["match_", "proof_", "eq_", "omega_", "fun_", "_private"].any (numbered s ·)
    | .num _ _ => true
    | _ => false) ||
  (match n with
   | .str _ s => generatedSuffixes.contains s
   | _ => false)

def splitList (s : String) : List String := (s.splitOn ",").filter (· ≠ "")

def argOf (args : List String) (flag : String) : Option String :=
  match args.dropWhile (· ≠ flag) with
  | _ :: v :: _ => some v
  | _ => none

def oneLine (s : String) : String := s.map fun c => if c == '\n' || c == '\t' then ' ' else c

unsafe def main (args : List String) : IO UInt32 := do
  let sysroot ← findSysroot
  let projectPaths : System.SearchPath := System.SearchPath.parse ((argOf args "--path").getD "")
  searchPathRef.set ((← getBuiltinSearchPath sysroot) ++ projectPaths)
  let mods := splitList ((argOf args "--modules").getD "")
  if mods.isEmpty then
    IO.println "ERROR\tno modules given"; return 1
  let env ← importModules (mods.toArray.map fun m => { module := m.toName }) {} (loadExts := false)
  let env := env.setExporting false
  let wanted : NameSet := mods.foldl (fun s m => s.insert m.toName) {}
  let all := env.constants.map₁.foldl (fun (acc : Array (Name × ConstantInfo)) n c => acc.push (n, c)) #[]
  for (n, ci) in all.qsort (fun a b => Name.quickLt a.1 b.1) do
    let some idx := env.getModuleIdxFor? n | continue
    let modName := env.header.moduleNames[idx.toNat]!
    unless wanted.contains modName do continue
    let (shown, isPriv) := match privateToUserName? n with
      | some u => (u, true)
      | none => (n, false)
    if isGenerated shown || ci matches ConstantInfo.recInfo _ then continue
    let value : String := match ci with
      | ConstantInfo.thmInfo _ => ""
      | ConstantInfo.defnInfo v => toString (hash v.value)
      | ConstantInfo.opaqueInfo v => toString (hash v.value)
      | ConstantInfo.inductInfo v => s!"{v.numParams} {v.numIndices} {v.ctors}"
      | _ => ""
    let name := (if isPriv then "private " else "") ++ shown.toString
    IO.println s!"DECL\t{name}\t{kindOf ci}\t{modName}\t{oneLine (toString ci.type)}\t{value}"
  return 0
