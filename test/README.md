# HTTP detour launch argument test

```sh
python3 src/indooruav_http/test/forward_pause_launch_args_test.py
```

The test compiles the actual launch argument helpers with the real staged-route parser. Only ROS package lookup/logging is replaced, and all YAML files live in a temporary directory. It checks stage-only, hover-only, off, forbidden descent detour, invalid/no-stop route bypass, and shell quoting. `--baseline` uses git HEAD and is expected to fail the stage-only assertion until the change is committed.
