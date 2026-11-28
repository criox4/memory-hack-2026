#!/bin/sh
# Runs once at image build time, with internet. The container is offline afterwards.
set -e
python -c "from fastembed import TextEmbedding; TextEmbedding('nomic-ai/nomic-embed-text-v1.5-Q', cache_dir='/opt/models')"
