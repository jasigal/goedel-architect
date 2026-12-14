{
  description = "Blueprint generation and formal theorem proving in Lean 4";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

    pyproject-nix = {
      url = "github:pyproject-nix/pyproject.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    uv2nix = {
      url = "github:pyproject-nix/uv2nix";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
    };

    pyproject-build-systems = {
      url = "github:pyproject-nix/build-system-pkgs";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
      inputs.uv2nix.follows = "uv2nix";
    };

    kimina = {
      url = "github:project-numina/kimina-lean-server/fb2393de3461db35eda4c714e3fd21187e92ec90";
      flake = false;
    };
    repl = {
      url = "github:leanprover-community/repl/0e9e6e2962ab0a51440513d9ee028c8aa66bb53b";
      flake = false;
    };
    lean-LeanArchitect = {
      url = "github:hanwenzhu/LeanArchitect/d7da3d7c0b38a32d107210e1c2e18283f0e66498";
      flake = false;
    };
    lean-mathlib = {
      url = "github:leanprover-community/mathlib4/a3a10db0e9d66acbebf76c5e6a135066525ac900";
      flake = false;
    };
    lean-Cli = {
      url = "github:mhuisi/lean4-cli/55c37290ff6186e2e965d68cf853a57c0702db82";
      flake = false;
    };
    lean-batteries = {
      url = "github:leanprover-community/batteries/b25b36a7caf8e237e7d1e6121543078a06777c8a";
      flake = false;
    };
    lean-plausible = {
      url = "github:leanprover-community/plausible/009dc1e6f2feb2c96c081537d80a0905b2c6498f";
      flake = false;
    };
    lean-LeanSearchClient = {
      url = "github:leanprover-community/LeanSearchClient/5ce7f0a355f522a952a3d678d696bd563bb4fd28";
      flake = false;
    };
    lean-importGraph = {
      url = "github:leanprover-community/import-graph/8f497d55985a189cea8020d9dc51260af1e41ad2";
      flake = false;
    };
    lean-proofwidgets = {
      url = "github:leanprover-community/ProofWidgets4/c04225ee7c0585effbd933662b3151f01b600e40";
      flake = false;
    };
    lean-aesop = {
      url = "github:leanprover-community/aesop/cb837cc26236ada03c81837bebe0acd9c70ced7d";
      flake = false;
    };
    lean-Qq = {
      url = "github:leanprover-community/quote4/bd58c9efe2086d56ca361807014141a860ddbf8c";
      flake = false;
    };
  };

  outputs =
    {
      nixpkgs,
      pyproject-nix,
      uv2nix,
      pyproject-build-systems,
      ...
    }@inputs:
    let
      inherit (nixpkgs) lib;
      forAllSystems = lib.genAttrs [
        "x86_64-linux"
        "aarch64-linux"
        "aarch64-darwin"
      ];

      workspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = ./.; };
      workspaceOverlay = workspace.mkPyprojectOverlay { sourcePreference = "wheel"; };
    in
    {
      packages = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          basePythonSet = pkgs.callPackage pyproject-nix.build.packages {
            python = pkgs.python312;
          };
          pythonSet = basePythonSet.overrideScope (
            lib.composeManyExtensions [
              pyproject-build-systems.overlays.wheel
              workspaceOverlay
            ]
          );
          kiminaWorkspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = ./nix/kimina; };
          kiminaPythonSet = basePythonSet.overrideScope (
            lib.composeManyExtensions [
              pyproject-build-systems.overlays.wheel
              (kiminaWorkspace.mkPyprojectOverlay { sourcePreference = "wheel"; })
            ]
          );
          kiminaEnv = kiminaPythonSet.mkVirtualEnv "kimina-lean-server-env" kiminaWorkspace.deps.default;
          lean = pkgs.callPackage ./nix/lean.nix { inherit inputs; };
          server = pkgs.callPackage ./nix/kimina.nix {
            inherit kiminaEnv lean;
            src = inputs.kimina;
          };
          application = (pythonSet.mkVirtualEnv "goedel-architect" workspace.deps.default).overrideAttrs (
            old: {
              meta = (old.meta or { }) // {
                mainProgram = "goedel-architect";
              };
            }
          );
        in
        {
          default = application.overrideAttrs (old: {
            postInstall = (old.postInstall or "") + ''
              ln -s ${lib.getExe server} "$out/bin/goedel-architect-lean-server"
            '';
          });
          goedel-architect = application;
          lean-server = server;
          lean-project = lean.project;
          lean-repl = lean.repl;
          lean-toolchain = lean.toolchain;
        }
      );
    };
}
