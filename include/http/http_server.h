#ifndef INDOORUAV_HTTP_SERVER_H
#define INDOORUAV_HTTP_SERVER_H

#include <atomic>
#include <cstdlib>
#include <future>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include <nav_msgs/Odometry.h>
#include <ros/package.h>
#include <ros/ros.h>
#include <std_msgs/Float32MultiArray.h>
#include <std_msgs/String.h>
#include <std_srvs/Empty.h>
#include <yaml-cpp/yaml.h>

#include <http/httplib/httplib.h>

namespace indooruav_http {

class HttpServer {
public:
	HttpServer(ros::NodeHandle& nh, int port);
	~HttpServer();

	bool Start();
	void Stop();

private:
	void SetupPublishers(ros::NodeHandle& nh);
	void SetupRoutes();
	void SetupCommandClients(ros::NodeHandle& nh);

	void HandleAirlineInfo(const httplib::Request& req, httplib::Response& res);
	void HandleCommand(const httplib::Request& req, httplib::Response& res);
	void HandlePointAngleSet(const httplib::Request& req, httplib::Response& res);

	void StateCallback(const std_msgs::String::ConstPtr& msg);
	void LocalizationCallback(const nav_msgs::Odometry::ConstPtr& msg);
	bool LaunchNodesForTakeoff();
	void DiagnosticCallback(const std_msgs::Float32MultiArray::ConstPtr& msg);
	void CheckTakeoff(const ros::SteadyTimerEvent&);
	bool LocalizationReady(ros::SteadyTime now) const;
	bool StableEnough(ros::SteadyTime now) const;
	bool Expired(ros::SteadyTime now) const;

	bool CallCommandService(int command_mode);
	bool GetIntParam(const httplib::Request& req, const std::string& key, int* value) const;
	bool GetStringParam(const httplib::Request& req, const std::string& key, std::string* value) const;

	void SendResult(httplib::Response& res, int result_code) const;

private:
	int port_ = 0;
	std::unique_ptr<httplib::Server> server_;
	std::unique_ptr<std::thread> server_thread_;
	std::atomic<bool> is_running_{false};

	ros::NodeHandle nh_;

	ros::Publisher airline_info_pub_;
	ros::Publisher airline_key_pub_;
	std::string airline_info_topic_;
	std::string airline_key_topic_;
	std::string airline_key_param_;

	std::unordered_map<int, std::string> command_service_names_;
	std::unordered_map<int, ros::ServiceClient> command_clients_;
	double command_service_wait_timeout_sec_ = 1.0;

	ros::SteadyTimer takeoff_timer_;
	ros::Subscriber diagnostic_sub_;
	ros::SteadyTime requested_, stable_since_, diagnostic_received_, check_started_;
	enum class CheckResult { Unlocalized, Waiting, Ready };
	std::future<CheckResult> reloc_check_;
	bool check_icp_stability_, check_icp_timeout_, check_lidar_queue_;
	struct {
		ros::SteadyTime paused_since, last_success, last_failure;
		float successes = -1, failures = -1;
		bool waiting_for_match = false;
		int queued_frames = 0, weak_frames = 0;
	} diagnostic_;
	double check_interval_s_, stable_s_, timeout_s_, max_delay_ms_;
	double odometry_timeout_s_ = 0.2;
	bool takeoff_pending_ = false;
	bool forward_pause_requested_ = false;
	bool forward_detour_requested_ = false;
	std::vector<pid_t> launched_pids_;

	ros::Subscriber localization_sub_;
	ros::Time localization_stamp_;
	ros::SteadyTime localization_received_;
	ros::Time takeoff_requested_at_;

	ros::Subscriber state_sub_;
	std::string current_state_{"Await"};
	std::mutex state_mutex_;
};

}  // namespace indooruav_http

#endif  // INDOORUAV_HTTP_SERVER_H