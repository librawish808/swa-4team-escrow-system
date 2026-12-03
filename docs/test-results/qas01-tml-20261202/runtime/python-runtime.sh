#!/bin/sh
runtime=/home/tmluser2/escrow-qas01-tml-20261202/runtime/rootfs
export PYTHONHOME="$runtime/usr/local"
export LD_LIBRARY_PATH="$runtime/usr/local/lib:$runtime/usr/lib/x86_64-linux-gnu"
exec "$runtime/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2" --library-path "$LD_LIBRARY_PATH" "$runtime/usr/local/bin/python3.12" "$@"
