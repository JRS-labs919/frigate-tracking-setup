#!/usr/bin/env bash
# Build the JRS labs Frigate image and prepare this folder to run it.
#
#   ./install.sh            build for a PC without an NVIDIA card
#   ./install.sh nvidia     build for a PC with an NVIDIA card
#
# Safe to run again: it updates the source and rebuilds, and never overwrites
# your config/config.yml or .env.
set -euo pipefail

FORK="https://github.com/JRS-labs919/frigate.git"
BRANCH="jrs-0.18"
# the version this kit was written and tested against
COMMIT="1e5e686b3aae3edd574cd761824c902eb4cc1f1a"
VARIANT="${1:-cpu}"

cd "$(dirname "$0")"

for tool in git docker; do
    command -v "$tool" >/dev/null || { echo "Please install $tool first."; exit 1; }
done
docker compose version >/dev/null 2>&1 || { echo "Please install the Docker Compose plugin first."; exit 1; }

echo "== 1/4 Getting the source"
if [ ! -d src/.git ]; then
    git clone --branch "$BRANCH" --depth 200 "$FORK" src
fi
git -C src fetch --depth 200 origin "$BRANCH"
git -C src checkout --quiet "$COMMIT"
SHORT="$(git -C src rev-parse --short=9 HEAD)"

echo "== 2/4 Building the web interface (a few minutes)"
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e npm_config_cache=/tmp/npm \
    -v "$PWD/src/web:/web:z" -w /web node:24-bookworm-slim \
    sh -c "npm ci --no-audit --no-fund && npm run build"

echo "== 3/4 Building the Frigate image"
TAG="frigate-jrs:0.18.2-$SHORT"
# the source's own .dockerignore leaves out the web build made above
printf '.git\ndocs/\nweb/node_modules/\n' > src/docker/jrs/Dockerfile.dockerignore
docker build -f src/docker/jrs/Dockerfile --build-arg "VERSION=0.18.2-jrs.$SHORT" -t "$TAG" src

if [ "$VARIANT" = "nvidia" ]; then
    echo "   adding NVIDIA support (downloads several GB)"
    docker build -f src/docker/jrs/Dockerfile.nvidia --build-arg "BASE=$TAG" -t "$TAG-nvidia" src
    TAG="$TAG-nvidia"
fi

echo "== 4/4 Preparing this folder"
mkdir -p config storage
[ -f config/config.yml ] || cp config/config.example.yml config/config.yml
[ -f .env ] || cp .env.example .env
if grep -q '^FRIGATE_IMAGE=' .env; then
    sed -i "s#^FRIGATE_IMAGE=.*#FRIGATE_IMAGE=$TAG#" .env
else
    echo "FRIGATE_IMAGE=$TAG" >> .env
fi

echo
echo "Done. Image: $TAG"
echo "Next: follow 'Step 3' in README.md (camera login, camera addresses, detection model)."
