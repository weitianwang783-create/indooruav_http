#!/usr/bin/env python3
"""Test actual HTTP helpers with temporary packages and the real staged route parser.
Use --baseline to verify that HEAD fails the stage-only launch regression.
"""
from pathlib import Path
import subprocess
import sys
import tempfile

http = Path(__file__).resolve().parents[1]
src = http.parent
source = (http/'src/http_server.cpp').read_text()
if '--baseline' in sys.argv:
    source = subprocess.check_output(['git', '-C', str(http), 'show', 'HEAD:src/http_server.cpp'], text=True)
helpers = source[source.index('std::string ShellQuote('):source.index('std::string ReadYamlValue(')]
call = 'ForwardPauseLaunchArgs(&detour)' if 'ForwardPauseLaunchArgs(bool*' in helpers else 'ForwardPauseLaunchArgs()'
program = r'''
#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <string>
#include <yaml-cpp/yaml.h>
#include <indooruav_waypoint/cruise_route.hpp>
std::string package_root;
namespace ros { namespace package {
std::string getPath(const std::string& name) { return package_root + "/" + name; }
}}
#define ROS_WARN(...) ((void)0)
''' + helpers + r'''
int main(int argc, char** argv) {
    package_root = argv[1];
    bool detour = false;
    try {
        auto args = '''+call+r''';
        std::cout << (detour ? "detour=true " : "detour=false ") << args;
    } catch (const std::exception& error) {
        std::cerr << error.what();
        return 2;
    }
}
'''
with tempfile.TemporaryDirectory(prefix='http-detour-test-') as tmp:
    folder = Path(tmp)
    generated = folder/'helpers.cpp'
    generated.write_text(program)
    binary = folder/'launch_args'
    subprocess.run(['g++', '-std=c++14', str(generated), str(src/'indooruav_waypoint/src/cruise_route.cpp'),
                    '-I'+str(src/'indooruav_waypoint/include'), '-I'+str(src/'indooruav_avoidance/include'),
                    '-I/usr/include/eigen3', '-lyaml-cpp', '-o', str(binary)], check=True)
    config = folder/'indooruav_avoidance/config/spatial_observation.yaml'
    config.parent.mkdir(parents=True)
    tracker = folder/'indooruav_waypoint/config/config.yaml'
    tracker.parent.mkdir(parents=True)
    tracker.write_text('indooruav_waypoint:\n  waypoint_tracker:\n    waypoints_file_path: route.yaml\n')
    route = tracker.parent.parent/'route.yaml'
    valid_route = '''waypoints:
  - {x: 0, y: 0, z: 0, yaw_deg: 0}
  - {x: 0, y: 0, z: 1, yaw_deg: 0, transition: start}
  - {x: 1, y: 0, z: 1, yaw_deg: 0, stop: true, transition: end}
  - {x: 1, y: 0, z: 0, yaw_deg: 0}
'''
    route.write_text(valid_route)
    def run(modes, scan_ascent=None):
        config.write_text('forward_pause_modes:\n'+''.join('  '+key+': "'+value+'"\n' for key,value in modes.items())+
                          "cloud_frame: \"frame with ' quote\"\nsource_clock_confirmed: true\n"+
                          (f"detour_scan_ascent: {str(scan_ascent).lower()}\n" if scan_ascent is not None else ""))
        return subprocess.run([str(binary), str(folder)], text=True, capture_output=True)
    stage_only = {'climb':'stage_avoidance', 'roof_cruise':'off', 'descend':'off'}
    result = run(stage_only)
    assert result.returncode == 0 and 'forward_detour_enabled:=true' in result.stdout, result
    assert 'forward_obstacle_pause_config:=' in result.stdout, 'stage-only must retain detector launch/config'
    assert 'forward_pause_source_ros_clock:=true' in result.stdout
    assert 'detour_scan_ascent:=false' in result.stdout, 'missing shared switch keeps legacy climb'
    result = run(stage_only, scan_ascent=True)
    assert result.returncode == 0 and 'detour_scan_ascent:=true' in result.stdout, result
    result = run(stage_only, scan_ascent=False)
    assert result.returncode == 0 and 'detour_scan_ascent:=false' in result.stdout, result
    result = run({'climb':'off', 'roof_cruise':'stage_avoidance', 'descend':'off'}, scan_ascent=True)
    assert result.returncode == 0 and 'detour_scan_ascent:=false' in result.stdout, result
    assert "'\\''" in result.stdout, 'shell arguments must quote embedded apostrophes'
    result = run({'climb':'off', 'roof_cruise':'hover_only', 'descend':'off'})
    assert result.returncode == 0 and 'forward_detour_enabled:=false' in result.stdout
    result = run({'climb':'off', 'roof_cruise':'off', 'descend':'off'})
    assert result.returncode == 0 and result.stdout.strip() == 'detour=false'
    result = run({'climb':'off', 'roof_cruise':'off', 'descend':'stage_avoidance'})
    assert result.returncode == 2, 'descent detour must remain forbidden'
    route.write_text('waypoints: []\n')
    result = run(stage_only)
    assert result.returncode == 0 and result.stdout.strip() == 'detour=false', 'invalid route must not launch detour'
    route.write_text(valid_route.replace('stop: true, ', ''))
    result = run(stage_only)
    assert result.returncode == 0 and result.stdout.strip() == 'detour=false', 'route without stops remains bypassed'
    print('PASS HTTP stage-only/hover/off/descent/route validation/quoting')
