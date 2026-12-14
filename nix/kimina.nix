{
  lib,
  runCommand,
  writeShellApplication,
  kiminaEnv,
  lean,
  src,
}:
let
  serverSources = runCommand "kimina-lean-server-source" { } ''
    mkdir -p "$out"
    cp -R ${src}/server ${src}/client "$out/"
    chmod -R u+w "$out"
    # Optional database calls are already guarded by db.connected upstream.
    printf 'prisma = None\n' > "$out/server/prisma_client.py"
    # Kimina already configures Loguru separately from the FastAPI constructor.
    substituteInPlace "$out/server/main.py" \
      --replace-fail '        logger=logger,' ""
    # Supply the compiled Lean import path directly, outside a mutable Lake project.
    substituteInPlace "$out/server/repl.py" \
      --replace-fail '            "lake",' "" \
      --replace-fail '            "env",' ""
  '';
in
writeShellApplication {
  name = "goedel-architect-lean-server";
  meta.mainProgram = "goedel-architect-lean-server";
  runtimeInputs = [ lean.toolchain ];
  text = ''
    if [[ -n "''${LEAN_SERVER_DATABASE_URL:-}" ]]; then
      echo "The packaged Lean server runs without database storage." >&2
      exit 2
    fi
    export LEAN_SERVER_HOST="''${LEAN_SERVER_HOST:-127.0.0.1}"
    export LEAN_SERVER_MAX_WAIT="''${LEAN_SERVER_MAX_WAIT:-3600}"
    export LEAN_SERVER_LEAN_VERSION="v${lean.toolchain.version}"
    export LEAN_SERVER_REPL_PATH="${lib.getExe lean.repl}"
    export LEAN_SERVER_PROJECT_DIR="${lean.project}"
    export LEAN_SYSROOT="${lean.toolchain}"
    export LEAN_PATH="${lean.searchPath}"
    # A full Mathlib import needs more address space with Lean 4.35.
    export LEAN_SERVER_MAX_REPL_MEM="''${LEAN_SERVER_MAX_REPL_MEM:-16G}"
    export LEAN_NUM_THREADS="''${LEAN_NUM_THREADS:-2}"
    export PYTHONPATH="${serverSources}:${serverSources}/client"
    cd "${serverSources}"
    exec ${kiminaEnv}/bin/python -m server "$@"
  '';
}
