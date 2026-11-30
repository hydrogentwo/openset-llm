import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AppleSilicon(unittest.TestCase):
    """install.sh and serve on an Apple Silicon Mac (M1-M5, arm64, macOS).

    The Mac is faked the way test_cpu_paths.py fakes an x86 CPU: `uname`, `sysctl`, `xcrun`, `xcrun --find metal`,
    `sw_vers`, `df`, `du` and the heavy tools (git/cmake/c++) are small scripts in front of the real ones on PATH, so
    the whole installer runs here and the build and clone steps only record that they were asked for.
    """

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.tools = self.work / 'tools'
        self.tools.mkdir()
        self.prefix = self.work / 'home'
        (self.prefix / 'bin').mkdir(parents=True)
        (self.prefix / 'models').mkdir()

    # ---------------------------------------------------------------- fixtures
    def command(self, name, source, directory=None):
        path = (directory or self.tools) / name
        path.write_text(source)
        path.chmod(0o755)
        return path

    def link(self, name):
        real = shutil.which(name)
        if real and not (self.tools / name).exists():
            (self.tools / name).symlink_to(real)

    def mac(self, ram_gb=16, metal=True, arch='arm64', os_name='Darwin'):
        self.command('uname', '#!/bin/sh\n'
                              f'case "$1" in -m) echo {arch} ;; -s) echo {os_name} ;; *) echo {os_name} ;; esac\n')
        self.command('sysctl', '#!/bin/sh\n'
                               f'case "$*" in *hw.memsize*) echo {ram_gb * 1024 ** 3} ;; '
                               '*hw.ncpu*) echo 10 ;; *brand_string*) echo "Apple M5" ;; *) echo 0 ;; esac\n')
        self.command('sw_vers', '#!/bin/sh\necho 26.0\n')
        # xcrun --find metal answers (or not); every call is recorded
        self.command('xcrun', '#!/bin/sh\n'
                              'printf "xcrun %s\\n" "$*" >> "$TOOL_LOG"\n'
                              f'[ "$*" = "--find metal" ] && exit {0 if metal else 1}\n'
                              'exit 0\n')
        for name in ('dirname', 'grep', 'cut', 'sed', 'awk', 'cat', 'mkdir', 'id', 'mv', 'rm', 'touch',
                     'head', 'mktemp', 'basename', 'flock', 'cksum', 'cp', 'nproc', 'sh', 'env', 'chmod'):
            self.link(name)
        self.command('df', "#!/bin/sh\nprintf 'Filesystem 1024-blocks Used Available Capacity Mounted\\n"
                           "fixture 999999999 0 999999999 0%% /\\n'\n")
        self.command('du', "#!/bin/sh\nprintf '0 fixture\\n'\n")
        self.command('python3', '#!/bin/sh\nexit 0\n')
        self.command('curl', '#!/bin/sh\nexit 22\n')
        for name in ('c++', 'ninja'):
            self.command(name, f'#!/bin/sh\nprintf "{name} %s\\n" "$*" >> "$TOOL_LOG"\n'
                               'exit 0\n')
        # git: a clone creates the checkout patches/apply.sh writes into
        self.command('git', '#!/bin/sh\n'
                            'printf "git %s\\n" "$*" >> "$TOOL_LOG"\n'
                            'if [ "$1" = clone ]; then for a in "$@"; do dest=$a; done\n'
                            '  mkdir -p "$dest/ggml/src/ggml-cpu" "$dest/gguf-py"; fi\n'
                            'exit 0\n')
        # cmake: the configure line is recorded; --build produces the engine the installer then checks and publishes
        self.command('cmake', '#!/bin/sh\n'
                              'printf "cmake %s\\n" "$*" >> "$TOOL_LOG"\n'
                              'if [ "$1" = --build ]; then\n'
                              '  mkdir -p "$2/bin"\n'
                              '  printf "#!/bin/sh\\nexit 0\\n" > "$2/bin/llama-server"\n'
                              '  printf "#!/bin/sh\\nexit 0\\n" > "$2/bin/llama-bench"\n'
                              '  chmod +x "$2/bin/llama-server" "$2/bin/llama-bench"\n'
                              'fi\n'
                              'exit 0\n')

    def env(self, **extra):
        env = {**os.environ, 'OPENSET_LLM_HOME': str(self.prefix), 'PATH': str(self.tools),
               'TOOL_LOG': str(self.work / 'tools.log')}
        for key in ('OPENSET_LLM_BIN_URL', 'HF_TOKEN'):
            env.pop(key, None)
        env.update(extra)
        return env

    def log(self):
        path = self.work / 'tools.log'
        return path.read_text() if path.exists() else ''

    def install(self, *args, **env):
        return subprocess.run(['/bin/bash', str(ROOT / 'install.sh'), *args], env=self.env(**env),
                              text=True, capture_output=True, timeout=30)

    def engine(self, metal=True):
        """An engine and model already in $PREFIX (a machine that installed once before)."""
        server = self.prefix / 'bin/llama-server'
        server.write_text(f'#!{shutil.which("python3")}\nimport json, os, sys\n'
                          'print(json.dumps({"argv": sys.argv[1:], "dyld": os.environ.get("DYLD_LIBRARY_PATH", "")}))\n')
        server.chmod(0o755)
        if metal:
            (self.prefix / 'bin/.metal').touch()
        (self.prefix / 'models/model.gguf').touch()

    def serve(self, *args, **env):
        return subprocess.run(['/bin/bash', str(ROOT / 'serve'), '--no-resume', *args], env=self.env(**env),
                              text=True, capture_output=True, timeout=20)

    @staticmethod
    def run_env(result):
        return json.loads(result.stdout.strip().splitlines()[-1])

    def argv(self, result):
        return self.run_env(result)['argv']

    # ---------------------------------------------------------------- install.sh
    def test_check_names_the_metal_path_and_the_soc(self):
        self.mac()
        result = self.install('--check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Apple M5', result.stdout)
        self.assertIn('Metal GPU', result.stdout)
        self.assertNotIn('AVX', result.stdout)
        self.assertIn('16384 MiB', result.stdout)

    def test_check_refuses_a_mac_with_too_little_memory(self):
        self.mac(ram_gb=4)
        result = self.install('--check')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('at least 8 GB', result.stderr)

    def test_check_refuses_an_intel_mac(self):
        self.mac(arch='x86_64')
        result = self.install('--check')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Intel Macs are not supported', result.stderr)

    def test_the_build_asks_for_metal_and_the_macos_toolchain(self):
        self.mac()
        (self.prefix / 'models/model.gguf').touch()     # the model is already there: build and pack only
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        log = self.log()
        self.assertIn('git clone', log)
        self.assertIn('xcrun --find metal', log)
        cmake_configure = [line for line in log.splitlines() if line.startswith('cmake -S')]
        self.assertTrue(cmake_configure, log)
        configure = cmake_configure[0]
        for flag in ('-DGGML_METAL=ON', '-DGGML_ACCELERATE=ON', '-DGGML_NATIVE=OFF', 'BUILD_SHARED_LIBS=ON',
                     'CMAKE_INSTALL_RPATH=@loader_path'):
            self.assertIn(flag, configure)
        self.assertNotIn('GGML_CPU_ALL_VARIANTS', configure)

    def test_no_metal_compiler_stops_with_a_clear_message(self):
        self.mac(metal=False)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('xcode-select --install', result.stderr)
        # before anything is cloned or downloaded
        self.assertNotIn('git clone', self.log())
        self.assertNotIn('cmake', self.log())

    def test_check_says_whether_the_toolchain_is_there(self):
        self.mac()
        self.assertIn('Metal compiler are installed', self.install('--check').stdout)
        self.mac(metal=False)
        self.assertIn('xcode-select --install', self.install('--check').stdout)

    def test_no_xcode_at_all_stops_with_a_clear_message(self):
        self.mac()
        (self.tools / 'xcrun').unlink()
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Xcode Command Line Tools', result.stderr)

    def test_prebuilt_is_refused_now_that_the_platform_check_runs_first(self):
        self.mac()
        result = self.install('--prebuilt')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('x86-64 Linux', result.stderr)

    def test_an_engine_from_a_linux_vm_is_replaced_by_a_metal_build(self):
        self.mac()
        self.engine(metal=False)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('was not built for Apple Silicon', result.stdout)
        self.assertTrue((self.prefix / 'bin/.metal').exists())

    def test_a_metal_engine_is_not_rebuilt_on_the_next_run(self):
        self.mac()
        (self.prefix / 'models/model.gguf').touch()
        self.assertEqual(self.install().returncode, 0)
        before = self.log().count('cmake -S')
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('skipping the build', result.stdout)
        self.assertEqual(self.log().count('cmake -S'), before)

    # ---------------------------------------------------------------- serve
    def test_metal_build_serves_from_the_gpu(self):
        self.mac()
        self.engine()
        result = self.serve()
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = self.argv(result)
        self.assertEqual(argv[argv.index('-ngl') + 1], '99')            # every layer on the GPU
        self.assertEqual(argv[argv.index('-c') + 1], '16384')           # 16 GB Mac default
        self.assertNotIn('-t', argv)                                    # threading is a CPU-kernel knob
        self.assertIn('GPU: Metal', result.stderr)

    def test_x86_only_caches_are_reported_and_dropped_on_the_gpu(self):
        self.mac()
        self.engine()
        for flag in ('--kv8', '--kv6', '--kv5', '--fl128'):
            with self.subTest(flag=flag):
                result = self.serve(flag)
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = self.argv(result)
                self.assertNotIn('-ctk', argv)
                self.assertNotIn('GGML_PTQ1_FL128', result.stderr)
                self.assertIn('x86 (AVX-512) options', result.stderr)

    def test_the_engine_gets_its_library_path_on_macos(self):
        self.mac()
        self.engine()
        result = self.serve()
        self.assertEqual(result.returncode, 0, result.stderr)
        # the .dylib files sit next to the binary; a copied-out binary would not find them through @loader_path alone
        self.assertTrue(self.run_env(result)['dyld'].split(':')[0].endswith('/home/bin'), self.run_env(result)['dyld'])

    def test_context_is_settable_on_the_gpu(self):
        self.mac()
        self.engine()
        argv = self.argv(self.serve('--ctx', '32768'))
        self.assertEqual(argv[argv.index('-c') + 1], '32768')

    def test_sixteen_gb_does_not_switch_speculation_off_for_lack_of_memory(self):
        self.mac(ram_gb=16)
        self.engine()
        result = self.serve('--ctx', '16384')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('lower-memory', result.stderr)
        self.assertNotIn('on < 12 GB RAM', result.stderr)

    def test_speculation_is_off_by_default_on_the_gpu_and_can_be_asked_for(self):
        self.mac()
        self.engine()
        result = self.serve()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('--spec-type', self.argv(result))
        self.assertIn('speculation is off on the Metal build', result.stderr)
        forced = self.serve('--spec')
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertIn('--spec-type', self.argv(forced))

    def test_start_on_a_mac_opens_the_page_with_open(self):
        self.mac()
        self.engine()
        app = self.work / 'app'
        app.mkdir()
        shutil.copyfile(ROOT / 'start', app / 'start')
        (app / 'serve').write_text('#!/bin/sh\nexit 0\n')     # the real serve would need a model and a server
        (self.tools / 'serve').unlink(missing_ok=True)
        opened = self.work / 'opened'
        self.command('open', f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{opened}"\n')
        self.command('sleep', '#!/bin/sh\nexit 0\n')
        self.link('seq')
        self.link('bash')
        # curl answers the readiness probe at once, so the open path runs without waiting
        self.command('curl', '#!/bin/sh\nexit 0\n')
        result = subprocess.run(['/bin/bash', str(app / 'start')], env=self.env(), text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(opened.read_text().strip(), 'http://127.0.0.1:8080')

    def test_linux_engine_on_a_mac_stays_on_the_cpu_path(self):
        self.mac()
        self.engine(metal=False)   # e.g. a Linux VM image, or an engine copied from an x86 machine
        result = self.serve()
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = self.argv(result)
        self.assertNotIn('-ngl', argv)
        self.assertIn('-t', argv)
        self.assertEqual(argv[argv.index('-c') + 1], '4096')
        self.assertNotIn('GPU: Metal', result.stderr)


if __name__ == '__main__':
    unittest.main()
