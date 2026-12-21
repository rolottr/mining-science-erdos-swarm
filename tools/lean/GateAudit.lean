module

/-
Out-of-band audit for tools/lean_gate.py. Run by the gate as

  lean --run tools/lean/GateAudit.lean --nonce N --path P1:P2 --modules M1,M2 [--theorems T1,T2]
       [--bridge THM --target TARGET [--refutes] [--uses T1,T2]] [--local L1,L2]

with the toolchain's own `lean` and no project directory on LEAN_PATH, so this file's `import Lean` can only
come from the toolchain. The audited modules are loaded as data with `importModules` (their syntax, macros,
elaborators and commands are not run, and their `initialize` blocks are not executed). The toolchain's
modules come first on the search path, so a project cannot shadow them.

For each theorem it walks the constants that the theorem's type and value use, transitively, and prints the
axioms it reaches (it does not read `#print axioms` output or any data the module stored about itself).
For the bridge it checks, with the kernel's definitional equality, that the bridge theorem's type is the
target's type (or its negation), that the target is a theorem, and that the target does not come from one of
the project's own modules (--local). With --uses it also reports, for each named theorem, whether the bridge
theorem's proof reaches it (transitively, through every constant the proof and its dependencies mention): a
bridge that proves the upstream statement on its own, without the project's theorem, is not evidence for that
theorem. "Reaches" means the constant occurs in the closure; it does not show that the proof needs it.

Output lines (tab-separated, each starting with the --nonce the gate chose for this run, so that nothing else
printing to the same stream can pass for the audit): AXIOMS name a,b,c | KIND name kind | UNKNOWN name |
BRIDGE OK thm target module | BRIDGE FAIL reason | USES thm yes|no. Exit 0 if the audit ran, 1 if something was unknown.
-/
import Lean
open Lean

partial def walk (env : Environment) (c : Name) : StateM (NameSet × NameSet) Unit := do
  if (← get).1.contains c then return
  modify fun (seen, ax) => (seen.insert c, ax)
  let go (e : Expr) : StateM (NameSet × NameSet) Unit := e.getUsedConstants.forM (walk env)
  match env.find? c with
  | some (.axiomInfo v)  => modify (fun (seen, ax) => (seen, ax.insert c)); go v.type
  | some (.defnInfo v)   => go v.type; go v.value
  | some (.thmInfo v)    => go v.type; go v.value
  | some (.opaqueInfo v) => go v.type; go v.value
  | some (.ctorInfo v)   => go v.type
  | some (.recInfo v)    => go v.type
  | some (.inductInfo v) => go v.type; v.ctors.forM (walk env)
  | some (.quotInfo v)   => go v.type
  | none                 => modify (fun (seen, ax) => (seen, ax.insert (`_unknown_constant ++ c)))

def kindOf : ConstantInfo → String
  | .axiomInfo _ => "axiom" | .defnInfo _ => "def" | .thmInfo _ => "theorem" | .opaqueInfo _ => "opaque"
  | .ctorInfo _ => "constructor" | .recInfo _ => "recursor" | .inductInfo _ => "inductive" | .quotInfo _ => "quot"

def splitList (s : String) : List String := (s.splitOn ",").filter (· ≠ "")

def argOf (args : List String) (flag : String) : Option String :=
  match args.dropWhile (· ≠ flag) with
  | _ :: v :: _ => some v
  | _ => none

def moduleOf (env : Environment) (n : Name) : Name :=
  match env.getModuleIdxFor? n with
  | some i => env.header.moduleNames[i.toNat]!
  | none => .anonymous

-- `main` is public so `lean --run` finds it under the Lean module system.
public unsafe def main (args : List String) : IO UInt32 := do
  let nonce := (argOf args "--nonce").getD ""
  let out (line : String) : IO Unit := IO.println s!"{nonce}\t{line}"
  let sysroot ← findSysroot
  let projectPaths : System.SearchPath := System.SearchPath.parse ((argOf args "--path").getD "")
  searchPathRef.set ((← getBuiltinSearchPath sysroot) ++ projectPaths)
  let mods := splitList ((argOf args "--modules").getD "")
  let thms := splitList ((argOf args "--theorems").getD "")
  let locals := splitList ((argOf args "--local").getD "")
  if mods.isEmpty then
    out "UNKNOWN\t(no modules given)"; return 1
  let env ← importModules (mods.toArray.map fun m => { module := m.toName }) {} (loadExts := false)
  let env := env.setExporting false
  let mut bad := false
  for t in thms do
    match env.find? t.toName with
    | none => out s!"UNKNOWN\t{t}"; bad := true
    | some ci =>
      out s!"KIND\t{t}\t{kindOf ci}"
      let (_, (_, ax)) := (walk env t.toName).run ({}, {})
      out s!"AXIOMS\t{t}\t{",".intercalate (ax.toList.map toString)}"
  if let (some b, some tg) := (argOf args "--bridge", argOf args "--target") then
    let refutes := args.contains "--refutes"
    match env.find? b.toName, env.find? tg.toName with
    | none, _ => out s!"BRIDGE FAIL\tbridge theorem {b} not found"; bad := true
    | _, none => out s!"BRIDGE FAIL\ttarget {tg} not found"; bad := true
    | some bi, some ti =>
      let tmod := moduleOf env tg.toName
      if !(ti matches .thmInfo _) then
        out s!"BRIDGE FAIL\ttarget {tg} is a {kindOf ti}, not a theorem: name the upstream theorem that states the problem"
      else if !(bi matches .thmInfo _) then
        out s!"BRIDGE FAIL\tbridge {b} is a {kindOf bi}, not a theorem"
      else if locals.contains tmod.toString then
        out s!"BRIDGE FAIL\ttarget {tg} is declared in {tmod}, one of the project's own modules, not upstream"
      else if bi.levelParams.length != ti.levelParams.length then
        out s!"BRIDGE FAIL\tuniverse parameters differ ({bi.levelParams} vs {ti.levelParams})"
      else
        let tty := ti.instantiateTypeLevelParams (bi.levelParams.map Level.param)
        let want := if refutes then mkApp (mkConst ``Not) tty else tty
        match Kernel.isDefEq env {} bi.type want with
        | .ok true => out s!"BRIDGE OK\t{b}\t{tg}\t{tmod}"
        | .ok false => out s!"BRIDGE FAIL\tthe type of {b} is not {if refutes then "the negation of " else ""}the type of {tg} (kernel definitional equality)"
        | .error _ => out s!"BRIDGE FAIL\tthe kernel could not compare the types of {b} and {tg}"
    if (env.find? b.toName).isSome then
      let (_, (seen, _)) := (walk env b.toName).run ({}, {})
      for u in splitList ((argOf args "--uses").getD "") do
        out s!"USES\t{u}\t{if seen.contains u.toName then "yes" else "no"}"
  return if bad then 1 else 0
