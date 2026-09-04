{
  nixpkgs,
  overlay,
  system,
}:
let
  pkgs = import nixpkgs {
    inherit system;
    overlays = [ overlay ];
  };
  inherit (pkgs) lib;
  python = pkgs.python3;
  numpy = ps: [ ps.numpy ];
  standard = python.withPackages numpy;
  indexed = python.withPackagesIndexed numpy;
in
{
  packages = {
    python-bench-standard = standard;
    python-bench-indexed = indexed;
  };

  apps = lib.optionalAttrs pkgs.stdenv.isLinux {
    bench = {
      type = "app";
      program = lib.getExe (
        pkgs.writeShellScriptBin "nix-python-import-bench" ''
          exec ${python.interpreter} ${../tests/bench.py} ${lib.getExe pkgs.strace} \
            ${standard}/bin/python ${indexed}/bin/python
        ''
      );
      meta.description = "Measure Python import syscalls with and without indexing";
    };
  };

  checks = import ../tests/nix/checks.nix {
    inherit
      nixpkgs
      overlay
      pkgs
      python
      system
      ;
  };

  devShell = pkgs.mkShell { packages = [ python ]; };
}
