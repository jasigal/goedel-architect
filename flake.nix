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
      url = "github:leanprover-community/repl/58bdde1ff173117960083cc5a052a11d51c49ff1";
      flake = false;
    };

    lean-architect = {
      url = "github:hanwenzhu/LeanArchitect/9f3bb53916b9d6fa05b7777389e1844f82b1c9a6";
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
          cliEnv = pythonSet.mkVirtualEnv "goedel-architect-env" workspace.deps.default;
          # Keep Python and dependency entry points out of the user's profile.
          application =
            withServer:
            pkgs.runCommand "goedel-architect" { meta.mainProgram = "goedel-architect"; } ''
              mkdir -p "$out/bin" "$out/libexec"
              ln -s ${cliEnv} "$out/libexec/goedel-architect"
              ln -s ${cliEnv}/bin/goedel-architect "$out/bin/goedel-architect"
              ${lib.optionalString withServer ''
                ln -s ${lib.getExe server} "$out/bin/goedel-architect-lean-server"
              ''}
            '';
        in
        {
          default = application true;
          goedel-architect = application false;
          lean-server = server;
          lean-project = lean.project;
          lean-repl = lean.repl;
          lean-toolchain = lean.toolchain;
        }
      );
    };
}
