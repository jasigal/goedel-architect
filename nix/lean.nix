{
  lib,
  leanPackages,
  inputs,
}:
let
  toolchain = leanPackages.lean4;
  inherit (toolchain) version;
  inherit (leanPackages) buildLakePackage;

  repl = buildLakePackage {
    pname = "lean-repl";
    inherit version;
    src = inputs.repl;
    leanPackageName = "REPL";
    buildTargets = [ "repl" ];
    isLibrary = false;
    meta.mainProgram = "repl";
  };

  architect = buildLakePackage {
    pname = "lean4-architect";
    inherit version;
    src = inputs.lean-architect;
    leanPackageName = "LeanArchitect";
    leanDeps = with leanPackages; [
      batteries
      Cli
    ];
    buildTargets = [ "+Architect:olean" ];
  };

  project = buildLakePackage {
    pname = "goedel-architect-lean-project";
    inherit version;
    src = ../lean;
    leanPackageName = "goedel_architect_env";
    leanDeps = [
      leanPackages.mathlib
      architect
    ];
    buildTargets = [ "+GoedelArchitectEnv:olean" ];
    postPatch = ''
      # Use the package set's toolchain and dependency overrides for this build.
      printf '%s\n' 'leanprover/lean4:v${version}' > lean-toolchain
      sed -i 's/^rev = .*/rev = "v${version}"/' lakefile.toml
      printf '%s\n' '{"version":"1.2.0","packagesDir":".lake/packages","packages":[]}' > lake-manifest.json
    '';
  };
in
{
  inherit toolchain repl project;
  searchPath = lib.makeSearchPath ".lake/build/lib/lean" ([ project ] ++ project.allLeanDeps);
}
