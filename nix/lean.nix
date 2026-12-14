{
  lib,
  stdenv,
  fetchurl,
  autoPatchelfHook,
  zstd,
  gitMinimal,
  jq,
  inputs,
}:
let
  version = lib.removePrefix "leanprover/lean4:v" (lib.trim (builtins.readFile ../lean/lean-toolchain));
  platform = {
    x86_64-linux = {
      suffix = "linux";
      hash = "sha256:056e2dc8564fc064a801e69f3eb18c044b9b546bc8b0e5a2c00247f8a1cb8ce6";
    };
    aarch64-linux = {
      suffix = "linux_aarch64";
      hash = "sha256:b256eec276baaaccc3eb3fa64d7ccff64f710b7caa074f305ba95e0013ad31e7";
    };
    aarch64-darwin = {
      suffix = "darwin_aarch64";
      hash = "sha256:01e7d9130464bc7d847baece07dfb2c4f48dd02e71b4b9a77d484914ea594efb";
    };
  }.${stdenv.hostPlatform.system};

  toolchain = stdenv.mkDerivation {
    pname = "lean-toolchain";
    inherit version;
    src = fetchurl {
      url = "https://github.com/leanprover/lean4/releases/download/v${version}/lean-${version}-${platform.suffix}.tar.zst";
      inherit (platform) hash;
    };
    nativeBuildInputs = [ zstd ] ++ lib.optional stdenv.hostPlatform.isLinux autoPatchelfHook;
    buildInputs = lib.optional stdenv.hostPlatform.isLinux stdenv.cc.cc.lib;
    dontBuild = true;
    dontStrip = true;
    dontPatchELF = true;
    preFixup = lib.optionalString stdenv.hostPlatform.isLinux ''
      addAutoPatchelfSearchPath "$out/lib/lean"
    '';
    installPhase = ''
      runHook preInstall
      mkdir -p "$out"
      cp -R LICENSE LICENSES bin include lib share src "$out/"
      runHook postInstall
    '';
    meta.mainProgram = "lean";
  };

  repl = stdenv.mkDerivation {
    pname = "lean-repl";
    inherit version;
    src = inputs.repl;
    nativeBuildInputs = [ toolchain ] ++ lib.optional stdenv.hostPlatform.isLinux autoPatchelfHook;
    buildInputs = [ toolchain ] ++ lib.optional stdenv.hostPlatform.isLinux stdenv.cc.cc.lib;
    preFixup = lib.optionalString stdenv.hostPlatform.isLinux ''
      addAutoPatchelfSearchPath "${toolchain}/lib/lean"
    '';
    buildPhase = ''
      runHook preBuild
      lake --no-cache build repl
      runHook postBuild
    '';
    installPhase = ''
      runHook preInstall
      install -Dm755 .lake/build/bin/repl "$out/bin/repl"
      runHook postInstall
    '';
    meta.mainProgram = "repl";
  };

  manifest = builtins.fromJSON (builtins.readFile ../lean/lake-manifest.json);
  copySources = lib.concatMapStringsSep "\n" (
    dep:
    let
      source = inputs."lean-${dep.name}";
    in
    assert source.rev == dep.rev;
    ''
      cp -R ${source} .lake/packages/${dep.name}
      chmod -R u+w .lake/packages/${dep.name}
    ''
  ) manifest.packages;

  # Lean embeds these JavaScript files when compiling ProofWidgets.
  widgetRelease = fetchurl {
    url = "https://github.com/leanprover-community/ProofWidgets4/releases/download/v0.0.85/ProofWidgets4.tar.gz";
    hash = "sha256:4e9bda0d02f8a8812bbd4416c6ded6fdf3c43c70c0caabdf3179fbee691ad469";
  };

  project = stdenv.mkDerivation {
    pname = "goedel-architect-lean-project";
    inherit version;
    src = ../lean;
    nativeBuildInputs = [ toolchain gitMinimal jq ];
    postPatch = ''
      mkdir -p .lake/packages
      ${copySources}
      # Map Lake's locked Git dependencies to the verified sources from flake.lock.
      jq '.packages |= map({name, inherited, manifestFile, configFile,
        type: "path", dir: (".lake/packages/" + .name)})' lake-manifest.json > local-manifest.json
      mv local-manifest.json lake-manifest.json
      substituteInPlace lakefile.toml \
        --replace-fail 'git = "https://github.com/leanprover-community/mathlib4.git"' 'path = ".lake/packages/mathlib"' \
        --replace-fail 'git = "https://github.com/hanwenzhu/LeanArchitect.git"' 'path = ".lake/packages/LeanArchitect"'
      sed -i '/^rev = /d' lakefile.toml

      widgetDir=.lake/packages/proofwidgets
      mkdir -p "$widgetDir/.lake/build"
      tar -xzf ${widgetRelease} -C "$widgetDir/.lake/build" ./js
      substituteInPlace "$widgetDir/lakefile.lean" \
        --replace-fail 'preferReleaseBuild := true' 'preferReleaseBuild := false' \
        --replace-fail 'needs := #[widgetJsAll]' 'precompileModules := false'
    '';
    buildPhase = ''
      runHook preBuild
      export LEAN_NUM_THREADS="$NIX_BUILD_CORES"
      lake --no-cache build +GoedelArchitectEnv:olean
      runHook postBuild
    '';
    installPhase = ''
      runHook preInstall
      mkdir -p "$out/lib/lean"
      for moduleDir in .lake/packages/*/.lake/build/lib/lean .lake/build/lib/lean; do
        if [ -d "$moduleDir" ]; then
          cp -R "$moduleDir/." "$out/lib/lean/"
        fi
      done
      runHook postInstall
    '';
  };
in
{
  inherit toolchain repl project;
}
