#!/bin/bash
# Build the pieces, CPU only, at nice 5 with NPS5_BUILD_JOBS (default 4) jobs.
#   scripts/build.sh recomp        Go translator + packager (ps4-recomp, nps5) and its unit tests
#   scripts/build.sh kosmickrisp   Mesa KosmicKrisp with kosmickrisp/patches, into $NPS5_KK_WORK
#   scripts/build.sh kyty          Kyty GPU dylib (kyty_gpu.dylib), then the Metal renderer's (kyty_gpu_psm.dylib) where that builds
#   scripts/build.sh metal         only the Metal renderer's library; an error when it does not build (NPS5_BUILD_METAL=0: kyty leaves it out)
#   scripts/build.sh anyps5        AnyPS5 arm64 host libraries (PS5 system libraries, AGC driver, libnps5_gpu.dylib)
#   scripts/build.sh pkgfsd        the nps5-pkgfsd helper (cargo; `nps5 build <your .pkg>` needs it; a dump kept as a folder does not)
#   scripts/build.sh all           recomp, kosmickrisp, kyty, keel, anyps5 (a Keel library that does not build is reported, the rest goes on)
#   scripts/build.sh keel          keel_gpu.dylib (the v2.0 default runtime) into build-keel/; KEEL_LTO=thin, KEEL_PGO=gen|use=<file.profdata> (off by default)
# Steps and their prerequisites are described in BUILDING.md; each step prints what it produced.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/nps5-env.sh"
J="$NPS5_BUILD_JOBS"; N="nice -n 5"
# Every binary targets the oldest macOS we support, whatever macOS/SDK this Mac has (a driver built with the macOS 27 default
# compiles away its @available(macOS 27) checks and crashes on macOS 26). Checked after each step (scripts/check-minos.sh).
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-26.0}"
MINOS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/check-minos.sh"
need() { for t in "$@"; do command -v "$t" >/dev/null || { echo "build: missing tool '$t' (BUILDING.md, Prerequisites)" >&2; exit 2; }; done; }

recomp() {
  need go git
  cd "$NPS5_RECOMP_DIR"
  # audio decoders compiled into every translated program's runtime (nps5 build stops without them)
  git submodule update --init --depth 1 3rdparty/minimp3 3rdparty/libatrac9
  mkdir -p bin
  $N go build -p "$J" -o bin/ps4-recomp ./cmd/ps4-recomp
  $N go build -p "$J" -o bin/nps5 ./cmd/nps5
  "$MINOS" --max "$MACOSX_DEPLOYMENT_TARGET" bin/ps4-recomp bin/nps5
  echo "built: $NPS5_RECOMP_DIR/bin/ps4-recomp, bin/nps5"
}
kosmickrisp() {
  need git meson ninja python3
  local kk="$NPS5_PUBLIC_DIR/kosmickrisp"
  # build-kosmickrisp.sh applies <its folder>/patches/*.patch on the commit in <its folder>/MESA_COMMIT
  [ -n "${KK_VENV:-}" ] || python3 -c 'import mako, yaml, packaging' 2>/dev/null || {
    echo "build: python needs mako, pyyaml, packaging: \$NPS5_BREW_PREFIX/bin/python3 -m venv \$NPS5_KK_WORK/venv (Python >= 3.10, not macOS's 3.9) && \$NPS5_KK_WORK/venv/bin/pip install mako pyyaml packaging, then KK_VENV=\$NPS5_KK_WORK/venv" >&2; exit 2; }
  $N "$kk/build-kosmickrisp.sh" --arch arm64 --work "$NPS5_KK_WORK" --jobs "$J"
  if [ -f "$kk/EXPECTED_TREE" ] && [ -d "$NPS5_KK_WORK/mesa/.git" ]; then
    echo "expected source tree (BUILDING.md, step 3, has the command to compare): $(cat "$kk/EXPECTED_TREE")"
  fi
}
anyps5() {
  need cmake ninja glslangValidator
  [ -d "$NPS5_ANYPS5_DIR/.git" ] || { echo "build: no AnyPS5 checkout at $NPS5_ANYPS5_DIR: run scripts/fetch-components.sh anyps5 (BUILDING.md, step 1)" >&2; exit 2; }
  [ -e "$NPS5_BREW_PREFIX/lib/cmake/SDL2" ] || { echo "build: missing SDL2 under $NPS5_BREW_PREFIX (brew install sdl2-compat)" >&2; exit 2; }
  cd "$NPS5_ANYPS5_DIR"
  git submodule update --init --depth 1 3rdparty/ZArchive 3rdparty/stb 3rdparty/libjpeg-turbo 3rdparty/zstd 3rdparty/Vulkan-Headers 3rdparty/SPIRV-Headers 3rdparty/glslang
  $N cmake -S . -B build-arm64 -G Ninja -DAPS5_HOST_ARM64=ON -DCMAKE_BUILD_TYPE=Release
  # nps5_gpu (libnps5_gpu.dylib: the runtime's bridge, with the host side of the Kyty back end) is not part of `all`
  $N cmake --build build-arm64 -j "$J" --target libSceAgc libSceAgcDriver libkernel libc nps5_gpu
  local out="$NPS5_ANYPS5_DIR/build-arm64/core/libs/libs/unpatched"
  for f in libSceAgc.prx libSceAgcDriver.prx libkernel.prx libc.prx libnps5_gpu.dylib; do
    [ -f "$out/$f" ] || { echo "build: $out/$f was not produced" >&2; exit 1; }
  done
  "$MINOS" --max "$MACOSX_DEPLOYMENT_TARGET" "$out"/libc.prx "$out"/libkernel.prx "$out"/libnps5_gpu.dylib
  echo "built: $out (NPS5_ANYPS5_BUILD defaults to $NPS5_ANYPS5_DIR/build-arm64)"
}
pkgfsd() {
  command -v cargo >/dev/null || { echo "build: missing tool 'cargo' for the nps5-pkgfsd helper (needed only for a dump kept as a .pkg; a folder dump needs nothing). Install Rust: brew install rust, or https://rustup.rs, then run scripts/build.sh pkgfsd" >&2; exit 2; }
  [ -d "$NPS5_PKGFSD_DIR/.git" ] || { echo "build: no nps5-pkgfsd checkout at $NPS5_PKGFSD_DIR: run scripts/fetch-components.sh nps5-pkgfsd (BUILDING.md, step 1)" >&2; exit 2; }
  cd "$NPS5_PKGFSD_DIR"
  $N cargo build --release --locked
  [ -x target/release/nps5-pkgfsd ] || { echo "build: target/release/nps5-pkgfsd was not produced" >&2; exit 1; }
  "$MINOS" --max "$MACOSX_DEPLOYMENT_TARGET" target/release/nps5-pkgfsd
  echo "built: $NPS5_PKGFSD_DIR/target/release/nps5-pkgfsd (nps5 finds it there; NPS5_PKGFSD=<path> names another)"
}
kyty_configure() {
  need cmake ninja glslangValidator
  [ -e "$NPS5_BREW_PREFIX/lib/libSDL3.0.dylib" ] || { echo "build: missing $NPS5_BREW_PREFIX/lib/libSDL3.0.dylib (brew install sdl3)" >&2; exit 2; }
  cd "$NPS5_KYTY_DIR"
  git submodule update --init --recursive --depth 1
  local cfg=(-S . -B build-arm64 -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=arm64 -DKYTY_BUILD_LAUNCHER=OFF
     -DKYTY_GPU_SDL3_DYLIB="$NPS5_BREW_PREFIX/lib/libSDL3.0.dylib")
  # A Kyty that can leave the Metal renderer out of its project: what is wrong there must not cost the Vulkan one.
  # (ON is said every time: a build folder remembers an OFF.)
  if ! grep -q KYTY_METAL_RENDERER CMakeLists.txt; then $N cmake "${cfg[@]}"
  elif [ "${1:-}" = metal ]; then $N cmake "${cfg[@]}" -DKYTY_METAL_RENDERER=ON
  else $N cmake "${cfg[@]}" -DKYTY_METAL_RENDERER=ON || $N cmake "${cfg[@]}" -DKYTY_METAL_RENDERER=OFF
  fi
}
# The Metal renderer's library (docs/renderers.md), in the same build folder. Status 1 and one line when there is none: the Vulkan
# library does not need it, and without it every title starts with Vulkan.
metal_lib() {
  local lib=build-arm64/kyty_gpu_psm.dylib log=build-arm64/kyty_gpu_psm.log why=""
  if ! grep -q 'add_library(kyty_gpu_psm' CMakeLists.txt; then why="this Kyty does not have it"
  elif ! $N cmake --build build-arm64 -j "$J" --target kyty_gpu_psm 2>&1 | tee "$log"; then why="it does not build on this Mac ($NPS5_KYTY_DIR/$log)"
  elif [ ! -f "$lib" ]; then why="its build made no library ($NPS5_KYTY_DIR/$log)"
  elif ! "$MINOS" --max "$MACOSX_DEPLOYMENT_TARGET" "$lib"; then why="it would not run on every macOS we support"
  fi
  [ -n "$why" ] || { echo "built: $NPS5_KYTY_DIR/$lib (the Metal renderer, docs/renderers.md)"; return 0; }
  [ ! -f "$lib" ] || mv -f "$lib" "$lib.old"     # an older one is never left beside a newer Vulkan library
  echo "build: NO METAL RENDERER: $why. v2.0 has no other renderer to fall back to (nps5 run <id> --dry-run says what a start will use)." >&2
  return 1
}
metal() {
  kyty_configure metal
  metal_lib || exit 1
}
kyty() {
  kyty_configure
  $N cmake --build build-arm64 -j "$J" --target kyty_gpu kyty_msl_dump
  "$MINOS" --max "$MACOSX_DEPLOYMENT_TARGET" build-arm64/kyty_gpu.dylib build-arm64/kyty_msl_dump
  echo "built: $NPS5_KYTY_DIR/build-arm64/kyty_gpu.dylib (set NPS5_KYTY_GPU_LIB to it) and kyty_msl_dump (Metal shader generation)"
  [ "${NPS5_BUILD_METAL:-1}" = 0 ] || metal_lib || true
}
# keel_gpu.dylib (project Keel; docs/runtime-keel.md): its own build folder, never the Kyty one. Optional, both off unless asked:
#   KEEL_LTO=thin               ThinLTO for the whole library
#   KEEL_PGO=gen                instrumented build (run a title on it: LLVM_PROFILE_FILE=... then `xcrun llvm-profdata merge -o k.profdata *.profraw`)
#   KEEL_PGO=use=<file.profdata>  profile-guided build from that data (the file must exist)
keel() {
  need cmake ninja glslangValidator
  [ -e "$NPS5_BREW_PREFIX/lib/libSDL3.0.dylib" ] || { echo "build: missing $NPS5_BREW_PREFIX/lib/libSDL3.0.dylib (brew install sdl3)" >&2; exit 2; }
  cd "$NPS5_KYTY_DIR"
  grep -q 'add_library(keel_gpu' CMakeLists.txt || { echo "build: this Kyty has no keel_gpu target (the keel/main line has)" >&2; exit 2; }
  local f=""
  case "${KEEL_LTO:-}" in "") ;; thin) f="$f -flto=thin" ;; *) echo "build: KEEL_LTO is thin or unset, not '$KEEL_LTO'" >&2; exit 2 ;; esac
  case "${KEEL_PGO:-}" in
    "") ;;
    gen) f="$f -fprofile-instr-generate" ;;
    use=*) [ -f "${KEEL_PGO#use=}" ] || { echo "build: KEEL_PGO profile data not found: ${KEEL_PGO#use=}" >&2; exit 2; }
           f="$f -fprofile-instr-use=${KEEL_PGO#use=}" ;;
    *) echo "build: KEEL_PGO is gen or use=<file.profdata>, not '$KEEL_PGO'" >&2; exit 2 ;;
  esac
  [ -z "$f" ] || echo "build: keel_gpu flags:$f"
  $N cmake -S . -B build-keel -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=arm64 -DKYTY_BUILD_LAUNCHER=OFF \
     -DKYTY_GPU_SDL3_DYLIB="$NPS5_BREW_PREFIX/lib/libSDL3.0.dylib" -DKYTY_METAL_RENDERER=ON \
     -DCMAKE_C_FLAGS="$f" -DCMAKE_CXX_FLAGS="$f" -DCMAKE_OBJCXX_FLAGS="$f" -DCMAKE_SHARED_LINKER_FLAGS="$f"
  $N cmake --build build-keel -j "$J" --target keel_gpu
  [ -f build-keel/keel_gpu.dylib ] || { echo "build: build-keel/keel_gpu.dylib was not produced" >&2; exit 1; }
  "$MINOS" --max "$MACOSX_DEPLOYMENT_TARGET" build-keel/keel_gpu.dylib
  echo "built: $NPS5_KYTY_DIR/build-keel/keel_gpu.dylib (NPS5_KEEL_LIB; nps5 run <id> --runtime keel)"
}
for step in "${@:-help}"; do
  case "$step" in
    recomp|kosmickrisp|anyps5|kyty|metal|keel|pkgfsd) "$step" ;;
    all) recomp; kosmickrisp; kyty
         # the v2.0 default runtime (docs/runtime-keel.md); without it titles start on the Kyty runtime, so a failure is said, not fatal
         ( keel ) || echo "build: NO KEEL LIBRARY: scripts/build.sh keel failed (see above). Titles start on the Kyty runtime until it builds." >&2
         anyps5
         # the .pkg helper: only a dump kept as a .pkg needs it, so a missing cargo is said, not fatal
         ( pkgfsd ) || echo "build: no nps5-pkgfsd helper (see above); a dump kept as a folder does not need it, a .pkg does." >&2 ;;
    *) sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2 ;;
  esac
done
