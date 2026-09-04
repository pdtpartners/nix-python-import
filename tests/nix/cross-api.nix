{
  forPython,
  nixpkgs,
  system,
  overlay,
}:

let
  config.allowInsecurePredicate = _: true;
  crossTarget = if nixpkgs.lib.hasPrefix "aarch64-" system then "x86_64-linux" else "aarch64-linux";
  mkCrossPkgs =
    overlays:
    import nixpkgs {
      localSystem = system;
      crossSystem = crossTarget;
      inherit config overlays;
    };

  upstream = mkCrossPkgs [ ];
  decorated = mkCrossPkgs [ overlay ];

  upstreamTargetPython = upstream.python3;
  targetPython = decorated.python3;
  targetRegistryName = upstreamTargetPython.pythonAttr;
  upstreamTargetRegistry = upstream.pythonInterpreters.${targetRegistryName};
  targetRegistry = decorated.pythonInterpreters.${targetRegistryName};
  upstreamTargetEnvironment = upstreamTargetPython.withPackages (_: [ ]);
  targetEnvironment = targetPython.withPackages (_: [ ]);

  libraryTargetPython = forPython {
    pkgs = upstream;
    python = upstreamTargetPython;
  };

  upstreamBuildPython = upstream.buildPackages.python3;
  buildPython = decorated.buildPackages.python3;
  buildEnvironment = buildPython.withPackagesIndexed (_: [ ]);
in
assert targetPython.drvPath == upstreamTargetPython.drvPath;
assert targetRegistry.drvPath == upstreamTargetRegistry.drvPath;
assert !(targetPython ? withPackagesIndexed);
assert !(targetRegistry ? withPackagesIndexed);
assert targetEnvironment.drvPath == upstreamTargetEnvironment.drvPath;
assert libraryTargetPython.outPath == upstreamTargetPython.outPath;
assert !(libraryTargetPython ? withPackagesIndexed);
assert buildPython ? withPackagesIndexed;
assert buildPython.outPath == upstreamBuildPython.outPath;
assert buildPython.buildEnv.drvPath == upstreamBuildPython.buildEnv.drvPath;
assert buildEnvironment.python == buildPython;
decorated.runCommand "nix-python-import-cross-api-check" { } ''
  ${buildEnvironment}/bin/python -c '
  import sys, nix_importer
  assert any(isinstance(hook, nix_importer.Index) for hook in sys.path_hooks)
  '

  mkdir "$out"
''
