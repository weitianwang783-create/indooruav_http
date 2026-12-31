"""Run after sourcing devel/setup.bash. Private ROS master, mock services, no launches."""
import contextlib
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import tempfile
import time
import urllib.request

root = Path(__file__).resolve().parents[1]


def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def wait_port(p, proc):
    for _ in range(150):
        assert proc.poll() is None
        try:
            with socket.create_connection(('127.0.0.1', p), 0.1):
                return
        except OSError:
            time.sleep(.05)
    raise RuntimeError('startup timeout')


@contextlib.contextmanager
def running(*args):
    with sp.Popen(args) as proc:
        try:
            yield proc
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def exercise(binary):
    import rospy
    from indooruav_localize.srv import SlamRelocCheck
    from nav_msgs.msg import Odometry
    from std_msgs.msg import Float32MultiArray
    from std_srvs.srv import Empty

    rospy.init_node('test_gate')
    calls = []
    localized = False
    rospy.Service('/slam_reloc_check', SlamRelocCheck, lambda _: [localized])
    rospy.Service('/test_takeoff', Empty, lambda _: calls.append(time.monotonic()) or [])
    odom = rospy.Publisher('/Odometry_global', Odometry, queue_size=5)
    diag = rospy.Publisher('/latency_diag', Float32MultiArray, queue_size=5)
    p = port()
    url = f'http://127.0.0.1:{p}/sendCommand?siteId=1&deviceId=1&commandMode=1'

    def request():
        with urllib.request.urlopen(url, timeout=2) as reply:
            return json.load(reply)['resultCode']

    def feed(seconds, queue=0, lag=20, age=.02, period=.025, weak=0,
             successes=1, failures=0, stale=0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            m = Odometry()
            m.header.stamp = rospy.Time.now() - rospy.Duration(age)
            m.header.frame_id, m.child_frame_id = 'map', 'body'
            m.pose.pose.orientation.w = 1
            odom.publish(m)
            fields = [lag, queue, 0, 0, 0, stale, successes, failures]
            if weak is not None:
                fields.append(weak)
            diag.publish(Float32MultiArray(data=fields))
            time.sleep(period)

    with running(binary, f'_local_port:={p}', '_command_mode_1_service:=/test_takeoff',
                 '_takeoff_check_interval_s:=0.05', '_takeoff_stable_s:=0.5',
                 '_takeoff_timeout_s:=4.0') as server:
        wait_port(p, server)
        time.sleep(.3)
        assert request() == 1 and request() == 2
        feed(.65)
        assert not calls
        localized = True
        feed(.61, queue=1)
        feed(.61, lag=200)
        feed(.61, age=.4)
        assert not calls
        feed(.33)
        feed(.025, queue=1)
        feed(.42)
        assert len(calls) == 1, 'single queued frame must pause, not restart the timer'
        feed(.50)
        assert len(calls) == 1, 'expected one takeoff after sustained readiness'
        feed(.8)
        assert len(calls) == 1
        assert request() == 1
        feed(.32)
        time.sleep(.35)
        feed(.30)
        assert len(calls) == 1
        time.sleep(3.3)
        feed(.85)
        assert len(calls) == 1 and request() == 1, 'expired request must stay cancelled'
        print('PASS: ICP, queue, delay, stale data, reset, single dispatch and timeout')


    @contextlib.contextmanager
    def quick(name, *args, stable=.6, service='/test_takeoff'):
        nonlocal url
        p = port()
        url = f'http://127.0.0.1:{p}/sendCommand?siteId=1&deviceId=1&commandMode=1'
        with running(binary, '__name:=' + name, f'_local_port:={p}',
                     '_command_mode_1_service:=' + service, '_takeoff_check_interval_s:=0.04',
                     f'_takeoff_stable_s:={stable}', '_takeoff_timeout_s:=10.0', *args) as server:
            wait_port(p, server)
            time.sleep(.35)
            assert request() == 1
            yield len(calls)

    with quick('test_a6') as n:
        feed(.8, weak=None)
        feed(.8, weak=-1)
        assert len(calls) == n, 'missing A6 status or failed update allowed takeoff'
        feed(.45)
        feed(.05, weak=6)
        feed(.4)
        assert len(calls) == n, 'two fully weak scans must reset'
        feed(.025, weak=6)
        feed(.38, weak=5)
        assert len(calls) == n+1, 'one weak scan pauses, partial degeneracy is allowed'
    print('PASS: A6 missing, error, full and partial degeneracy')

    with quick('test_lidar') as n:
        feed(.45)
        feed(.025, queue=2)
        feed(.45)
        assert len(calls) == n, 'queue depth >= 2 must reset immediately'
        feed(.075, queue=1)
        feed(.45)
        assert len(calls) == n, 'three consecutive queue samples must reset'
        feed(.25, queue=1, period=.125)
        assert len(calls) == n, 'must not dispatch during a pause'
        feed(.08)
        assert len(calls) == n, 'paused duration must not count'
        feed(.35)
        assert len(calls) == n+1
    with quick('test_switches', '_takeoff_check_lidar_queue:=false') as n:
        feed(.4, queue=5, stale=8000)
        feed(.55, queue=5, failures=9, stale=8550)
        assert len(calls) == n+1
    print('PASS: queue reset, pause accounting, independent queue switch')

    with quick('test_icp', '_takeoff_check_icp_stability:=true') as n:
        feed(.15, successes=0)
        feed(.40)
        feed(.35, failures=1)
        assert len(calls) == n
        feed(.14, successes=2, failures=1)
        assert len(calls) == n, 'failed ICP time must not count'
        feed(.30, successes=2, failures=1)
        assert len(calls) == n+1, 'isolated failure should not discard earlier stability'
        time.sleep(.15)
        assert request() == 1
        feed(.12, successes=2, failures=1)
        feed(.38, successes=3, failures=1)
        feed(.06, successes=3, failures=2)
        feed(.12, successes=4, failures=2)
        feed(.06, successes=4, failures=3)
        feed(.36, successes=5, failures=3)
        assert len(calls) == n+1, 'second failure must reset'
        feed(.45, successes=5, failures=3)
        assert len(calls) == n+2
    print('PASS: ICP failure deltas, pause until recovery, reset and request isolation')

    with quick('test_icp_timeout', '_takeoff_check_icp_timeout:=true', stable=2.8) as n:
        feed(.12, successes=0)
        feed(3.15)
        assert len(calls) == n, 'constant success count must expire even with fresh diagnostics'
        feed(1.5, successes=2)
        feed(1.7, successes=3, failures=7)
        assert len(calls) == n+1, 'fresh successes, stability switch disabled'
    print('PASS: 2.5s ICP timeout is independent of failure threshold')

    with quick('test_late', service='/late_takeoff') as n:
        feed(1.2)
        assert len(calls) == n and request() == 2
        late = rospy.Service('/late_takeoff', Empty, lambda _: calls.append(time.monotonic()) or [])
        feed(.55)
        assert len(calls) == n+1
        late.shutdown()
    print('PASS: delayed service stays pending and dispatches once')


    # Run a fresh process with the production time window and a 10 Hz stream.
    p = port()
    url = f'http://127.0.0.1:{p}/sendCommand?siteId=1&deviceId=1&commandMode=1'
    with running(binary, '__name:=test_default', f'_local_port:={p}', '_command_mode_1_service:=/test_takeoff') as server:
        wait_port(p, server)
        time.sleep(.3)
        n = len(calls)
        start = time.monotonic()
        assert request() == 1
        feed(9.8, period=.1)
        assert len(calls) == n
        feed(1.3, period=.1)
        assert len(calls) == n+1 and calls[-1] - start >= 10
        print('PASS: default stable interval, dispatch at %.2fs' % (calls[-1] - start))


    # Only register names in our private master. No real obstacle nodes are launched.
    from rosgraph import Master
    (pkg / 'config/spatial_observation.yaml').write_text(
        'forward_pause_modes: {climb: hover_only, roof_cruise: hover_only, descend: "off"}')
    with quick('test_avoidance') as n:
        feed(1.0)
        assert len(calls) == n and request() == 2, 'missing nodes must wait'
        for node in ('/waypoint_tracker_node', '/forward_obstacle_pause', '/livox_observation'):
            Master(node).registerPublisher('/test_presence', 'std_msgs/String', rospy.get_node_uri())
        feed(.5)
        assert len(calls) == n+1
    print('PASS: delayed avoidance registration')


with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    binary = work / 'test_server'
    stub = work / 'stub.cpp'
    stub.write_text('extern "C" int __wrap_system(const char*) { return 0; }')
    flags = sp.check_output(['pkg-config', '--cflags', '--libs', 'roscpp', 'roslib'], text=True)
    sp.run(['g++', '-std=c++14', '-Iinclude', '-I../../devel/include',
            '-I../indooruav_waypoint/include', '-I../indooruav_avoidance/include',
            'src/http_server.cpp', 'node/node_http_server.cpp', stub, '-Wl,--wrap=system',
            '-L../../devel/lib', '-lindooruav_cruise_route', '-lyaml-cpp', *flags.split(), '-o', binary], cwd=root, check=True)
    pkg = work / 'indooruav_avoidance'
    (pkg / 'config').mkdir(parents=True)
    (pkg / 'package.xml').write_bytes((root.parent / pkg.name / 'package.xml').read_bytes())
    (pkg / 'config/spatial_observation.yaml').write_text('{}')
    wp = work / 'indooruav_waypoint'
    (wp / 'config').mkdir(parents=True)
    (wp / 'package.xml').write_bytes((root.parent / wp.name / 'package.xml').read_bytes())
    (wp / 'config/config.yaml').write_text(
        'indooruav_waypoint: {waypoint_tracker: {waypoints_file_path: route.yaml}}')
    (wp / 'route.yaml').write_text("""waypoints:
  - {x: 0, y: 0, z: 0, yaw_deg: 0, stop: true}
  - {x: 0, y: 0, z: 1, yaw_deg: 0, transition: start}
  - {x: 1, y: 0, z: 1, yaw_deg: 0, transition: end}
  - {x: 1, y: 0, z: 0, yaw_deg: 0}
""")
    master = port()
    os.environ.update(ROS_MASTER_URI=f'http://127.0.0.1:{master}', ROS_HOME=tmp,
                      ROS_IP='127.0.0.1', ROS_HOSTNAME='127.0.0.1',
                      ROS_PACKAGE_PATH=tmp + ':' + os.environ['ROS_PACKAGE_PATH'])
    with running('roscore', '-p', str(master)) as proc:
        wait_port(master, proc)
        exercise(binary)
