#!/bin/sh
set -eu
source_dir="$SRCROOT/TinySupport/Artifacts"
resources="$TARGET_BUILD_DIR/$UNLOCALIZED_RESOURCES_FOLDER_PATH"
[ -d "$resources" ] || mkdir -p "$resources"
cp "$source_dir/model.tzf" "$resources/model.tzf"
cp "$source_dir/silero_vad.onnx" "$resources/silero_vad.onnx"
cp "$source_dir/LICENSE.txt" "$resources/TinyASR-LICENSE.txt"
