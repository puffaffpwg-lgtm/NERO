#!/usr/bin/env bash
set -euo pipefail
export revision=n8.1.4-43-gfc652537fd
root="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$(cygpath -u "$VCToolsInstallDir")/bin/Hostx64/x64:/usr/bin:$PATH"
export PKG_CONFIG_PATH="$root/.release-tools/audio-minimal/prefix/lib/pkgconfig"
test "$(command -v make)" = /usr/bin/make
command -v make link
mkdir -p "$root/.release-build/audio-production/ffmpeg"
cd "$root/.release-build/audio-production/ffmpeg"
bash "$root/.release-tools/audio-minimal/FFmpeg-fc652537fd46691a7f29c9dcd2de4aaca45cec6f/configure" \
  --toolchain=msvc --arch=x86_64 --target-os=win64 \
  --prefix="$(cygpath -m "$root/.release-tools/audio-production/ffmpeg")" \
  --disable-autodetect --disable-gpl --disable-nonfree --disable-version3 \
  --disable-x86asm --disable-static --enable-shared --disable-doc --disable-debug \
  --disable-everything --disable-network --disable-devices \
  --enable-avcodec --enable-avformat --enable-avutil --enable-avfilter --enable-avdevice --enable-swscale --enable-swresample \
  --enable-ffmpeg --disable-ffplay --disable-ffprobe \
  --enable-protocol=pipe,file --enable-demuxer=wav,matroska,mov,mp3,ogg,flac \
  --enable-decoder=pcm_s16le,pcm_s16be,pcm_f32le,mp3,mp3float,aac,aac_fixed,opus,flac,vorbis \
  --enable-encoder=pcm_s16le,libopus --enable-muxer=pcm_s16le,wav,ogg,opus \
  --enable-parser=mpegaudio,aac,opus,flac,vorbis \
  --enable-filter=aresample,aformat,anull,abuffer,abuffersink,anullsrc,asetpts,volume \
  --enable-libopus
make -r -j2 REVISION=n8.1.4-43-gfc652537fd
make -r REVISION=n8.1.4-43-gfc652537fd install
for library in avformat avcodec avdevice avutil avfilter swscale swresample; do
  cp "lib$library/$library.lib" "$root/.release-tools/audio-production/ffmpeg/lib/$library.lib"
done
