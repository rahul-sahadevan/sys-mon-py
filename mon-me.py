import os
import subprocess
import psutil
import smtplib
import ssl
from email.message import EmailMessage
from datetime import datetime, timezone
import logging
from logging.handlers import TimedRotatingFileHandler

#setting up logging
# 1. Ensure log directory exists
LOG_DIR = "/var/log/sys-mon"
os.makedirs(LOG_DIR, exist_ok=True)

# 2. Configure logger
logger = logging.getLogger("sys_mon")
logger.setLevel(logging.INFO)

# Rotates every midnight, keeps last 30 days of logs
handler = TimedRotatingFileHandler(
    filename=os.path.join(LOG_DIR, "sys-mon.log"),
    when="midnight",
    interval=1,
    backupCount=30,
    encoding="utf-8"
)
# Appends date suffix like sys-mon.log.2026-12-08
handler.suffix = "%Y-%m-%d"

formatter = logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
handler.setFormatter(formatter)
logger.addHandler(handler)


################################################

#alert dictionory
alert = {}

#health check
def sysHealthCheck():

    threshold = 70
    #cpu
    get_cpu = psutil.cpu_percent(interval=1)
    #RAM
    ram_memory = psutil.virtual_memory()
    ram_total = ram_memory.total
    ram_available = ram_memory.available
    ram_used = ram_memory.used
    ram_usage = (ram_used / ram_total) * 100

    #disk
    disk_memory = psutil.disk_usage('/')
    disk_total = disk_memory.total
    disk_used = disk_memory.used
    disk_usage = (disk_used / disk_total) * 100


    #check cpu usage
    if get_cpu > threshold:
        alert['cpu'] = f"CPU usage is above threshold! Current Usage: {get_cpu}%"

    #check ram usage
    if ram_usage > threshold:
        alert['ram'] = f"RAM usage is above threshold! Current Usage: {ram_usage:.2f}%"
    #check disk usage
    if disk_usage > threshold:
        alert['disk'] = f"Disk usage is above threshold! Current Usage: {disk_usage:.2f}%"

    #check alert is empty or not
    if alert:
        logger.warning(f"System health alert detected: {alert}")
        return {
            "success":True,
            "message":"system health check status",
            "data":{
                "cpu": get_cpu,
                "ram": ram_usage,
                "disk": disk_usage,
                "alert": alert
            },
            "is_alert":True
        }
    logger.info(f"System health check passed: CPU={get_cpu}%, RAM={ram_usage:.2f}%, Disk={disk_usage:.2f}%")
    return {
            "success":True,
            "message":"system health check status",
            "data":{
                "cpu": get_cpu,
                "ram": ram_usage,
                "disk": disk_usage,
                "alert": alert
            },
            "is_alert":False
            }

#service check
def serviceCheck(services):
    failed_services = []
    for service in services:
        try:
            result = subprocess.run(["systemctl","is-active",service], capture_output=True, text=True)
            if result.returncode != 0:
                logger.error(f"Service {service} is not running properly. Status: {result.stdout.strip()}, Error: {result.stderr.strip()}")
                failed_services.append({
                    "service_name":service,
                    "status":result.stdout.strip(),
                    "error":result.stderr.strip()
                })
            else:
                logger.info(f"Service {service} is running properly. Status: {result.stdout.strip()}")
        except Exception as e:
            logger.exception(f"Error checking service {service}: {str(e)}")
            failed_services.append({
                "service_name":service,
                "status":"error",
                "error":str(e),
            })

    return {
            "success":True,
            "message":"service check status",
            "data":{
                "failed_services":failed_services,
                "alert":f"Some services are not running properly! {failed_services} services failed.",
            },
            "is_alert":True
        }

#nginx config check
def checkNginxConfig(service,retries,sleep_time):
    error_resp = {
        "status":False,
        "message": "Nginx config check failed!",
        "data":{
            "error":"Nginx config check failed!",
            "alert": alert
        },
        "is_alert": True
    }

    try:
        result = subprocess.run(["nginx","-t"],capture_output=True,text=True)
        returncode , stdout, stderr = result.returncode, result.stdout.strip(), result.stderr.strip()

        #retry service 

        if returncode != 0:
            for i in range(1,retries+1):
                logger.warning(f"Nginx config check failed! Attempt {i}/{retries}. Restarting service {service}...")
                restart_service = subprocess.run(["systemctl","restart",service],capture_output=True,text=True)
                check_service_config = subprocess.run(["nginx","-t"],capture_output=True,text=True)
                returncode , stdout, stderr = check_service_config.returncode, check_service_config.stdout.strip(), check_service_config.stderr.strip()

                if returncode == 0:
                    logger.info(f"Nginx config check success after restarting service {service}.")
                    return "Nnginx config check success"
                else:
                    print(f"Retrying {service} check... attempt {i}/{retries}")
                    if i < retries:
                        time.sleep(sleep_time)

            alert['nginx_config_check'] = f"Failed to get nginx config check! exist_code:{returncode},output={stdout}, error={stderr}"
            return error_resp
    except Exception as e:
        logger.exception(f"Error checking nginx config: {str(e)}")
        return {
            "success":False,
            "message":"nginx config check failed",
            "data":{
                "error":str(e),
                "alert":f"Nginx config check failed! Error: {str(e)}"
            },
            "is_alert":True
        }
#network check
def networkCheck():
    try:
        result = subprocess.run(["ping","-c","4","8.8.8.8"],capture_output=True ,text=True)
       # print(result)
        if result.returncode != 0:
            logger.error(f"Network check failed! Error: {result.stderr.strip()}")
            return {
                "success":False,
                "message":"network check failed",
                "data":{
                    "error":result.stderr.strip(),
                    "alert":f"Network check failed! Error: {result.stderr.strip()}"
                }
            }
    except Exception as e:
        logger.exception(f"Error during network check: {str(e)}")
        return {
            "success":False,
            "message":"network check failed",
            "data":{
                "error":str(e),
                "alert":f"Network check failed! Error: {str(e)}"
            },
            "is_alert":True
        }
    logger.info("Network check passed successfully.")
    return None

#upstream speed check
def upstreamSpeedCheck():
    get_upstream = subprocess.run(["awk", '/server/ {gsub(/[:;].*/, "", $2); print $2}',"/etc/nginx/sites-enabled/upstream.conf"],capture_output=True, text=True)
    upstream_domain = get_upstream.stdout.strip()

    error_resp = {
            "status":False,
            "message": "Upstream speed check failed!",
            "data":{
                "error":"Upstream speed check failed!",
                "alert": alert,
                },
            "is_alert": True
            }
    try:
        result = subprocess.run(["curl", "-o", "/dev/null", "-s", "-k", "--max-time", "10","-w", "%{http_code} %{time_total} %{speed_download}","https://"+upstream_domain], capture_output=True, text=True)
       # print(result)
        code_str,time_str,speed_str = result.stdout.split()
      #  print(code_str,time_str,speed_str)

        status_code = int(code_str)
        latency_ms = round(float(time_str) * 1000, 2)
        speed_mb = round(float(speed_str) / (1024 * 1024) , 2)
        print(status_code,latency_ms,speed_mb)
        #chek if status code is 200 or not
        if status_code != 200:
            alert["upstream_status_code"] = f"Failed to get upstream speed of domain:{upstream_domain}, code={status_code}"
            logger.error(f"Upstream speed check failed! Status code: {status_code}, Domain: {upstream_domain}") 
            return error_resp
        elif latency_ms > 200:
            alert["upstream_latency"] = f"Upstream speed latency is high for domain:{upstream_domain}, latency={latency_ms}ms"
            logger.warning(f"Upstream speed latency is high for domain:{upstream_domain}, latency={latency_ms}ms")
            return error_resp
        elif speed_mb < 1:
            alert["upstream_speed"] = f"Upstream speed is less than 1mbps for domain:{upstream_domain}, speed={speed_mb}mbps"
            logger.error(f"Upstream speed is less than 1mbps for domain:{upstream_domain}, speed={speed_mb}mbps")
            return error_resp
        else:
            logger.info(f"Upstream speed check passed successfully for domain:{upstream_domain}, status_code={status_code}, latency={latency_ms}ms, speed={speed_mb}mbps")
            return{
            "success":True,
            "message":"upstream speed check success",
            "data":{
                "error":None,
                "response": f"{status_code},{latency_ms},{speed_mb}"
                }
            }
    except Exception as e:
        logger.exception(f"Error during upstream speed check: {str(e)}")
        return {
            "success":False,
            "message":"upstream speed check failed",
            "data":{
                "error":str(e),
                "alert":f"Upstream speed check failed! Errorrr: {result.stderr.strip()}"
            },
            "is_alert":True
        }


#SSL certificate expiry check
def checkSSLCertExpiry():
    try:
        cmd = r"sudo nginx -T 2>/dev/null | grep -E '^\s*server_name\s+' | sed -E 's/^\s*server_name\s+//; s/;//' | tr ' ' '\n' | grep -vE '^(_|localhost|\"\"|\s*)$' | sort -u'"
        output = subprocess.run(cmd,shell=True,capture_output=True,text=True)
        domains = [d.strip() for d in output.splitlines() if d.strip()]
        print(domains)

        if not domains:
            logger.warning("No domains found in nginx config.")
            return {
                "success":False,
                "message":"No domains found in nginx config",
                "data":{
                    "error":"No domains found in nginx config",
                    "alert":"No domains found in nginx config"
                }
            }

        #if domains are found
        for domain in domains:
            cmd = f"echo | openssl s_client -servername {domain} -connect {domain}:443 2>/dev/null | openssl x509 -noout -dates | cut -d= -f2"
            output = subprocess.run(cmd,shell=True,capture_output=True,text=True)

            alert_days = 10

            expiry_date_str = output.stdout.strip()
            if not expiry_date_str:
                logger.warning(f"Failed to get SSL certificate expiry for domain:{domain}, output={output.stderr.strip()}")
                alert['ssl_cert_expiry'] = f"Failed to get SSL certificate expiry for domain:{domain}, output={output.stderr.strip()}"
                return {
                    "success":False,
                    "message":"Failed to get SSL certificate expiry",
                    "data":{
                        "error":output.stderr.strip(),
                        "alert":alert['ssl_cert_expiry']
                    },
                    "is_alert":True
                }
            #parse the time zone from string to datetime UTC
            expiry_date = datetime.strptime(expiry_str, "%b %d %H:%M:%S %Y GMT").replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            days_left = (expiry_date - now).days

            if expiry_date < now:
                logger.warning(f"SSL certificate for domain:{domain} has expired on {expiry_date_str}")
                alert['ssl_cert_expiry'] = f"SSL certificate for domain:{domain} has expired on {expiry_date_str}"
                return {
                    "success":False,
                    "message":"SSL certificate has expired",
                    "data":{
                        "error":f"SSL certificate for domain:{domain} has expired on {expiry_date_str}",
                        "alert":alert['ssl_cert_expiry']
                    },
                    "is_alert":True
                }
            elif days_left < alert_days:
                logger.warning(f"SSL certificate for domain:{domain} will expire in {days_left} days on {expiry_date_str}")
                alert['ssl_cert_expiry'] = f"SSL certificate for domain:{domain} will expire in {days_left} days on {expiry_date_str}"
                return {
                    "success":False,
                    "message":"SSL certificate is about to expire",
                    "data":{
                        "error":f"SSL certificate for domain:{domain} will expire in {days_left} days on {expiry_date_str}",
                        "alert":alert['ssl_cert_expiry']
                    },
                    "is_alert":True
                }
            else:
                logger.info(f"SSL certificate for domain:{domain} is valid and will expire in {days_left} days on {expiry_date_str}")
                return {
                    "success":True,
                    "message":"SSL certificate is valid",
                    "data":{
                        "alert":f"SSL certificate for domain:{domain} is valid and will expire in {days_left} days on {expiry_date_str}"
                    },
                    "is_alert":False
                }


    except Exception as e:
        logger.exception(f"Error checking SSL certificate expiry: {str(e)}")
        return {
            "success":False,
            "message":"Failed to check SSL certificate expiry",
            "data":{
                "error":str(e),
                "alert":f"failed to check SSL certificate expiry! Error: {str(e)}"
            },
            "is_alert":True
        }
#alert function
def alertCheckFunction():
    health_check  = sysHealthCheck()
    service_check = serviceCheck(["nginx","postgresql","redis"])
    network_check = networkCheck()
    upstream_check = upstreamSpeedCheck()
    nginx_config_check = checkNginxConfig('nginx',3,5)
    ssl_cert_check = checkSSLCertExpiry()
    if health_check['is_alert']:
        sendMail(health_check)
    if service_check['is_alert']:
        sendMail(service_check)
    if network_check and network_check['is_alert']:
        sendMail(network_check)
    if upstream_check and upstream_check['is_alert']:
        sendMail(upstream_check)
    if nginx_config_check and nginx_config_check['is_alert']:
        sendMail(nginx_config_check)
    if ssl_cert_check and ssl_cert_check['is_alert']:
        sendMail(ssl_cert_check)
    return None

#mail function
def sendMail(message):
    msg = EmailMessage()
    msg["Subject"] = "Server Alert"
    msg["From"] = os.environ["SMTP_USER"]
    msg["To"] = "rahuldevops0123@gmail.com"
    print(message)
    if message:
        msg.set_content(f"Alert: {str(message['data']['alert'])}")


    smtp_server = "smtp.gmail.com"
    smtp_port = 587
    smtp_user = os.environ["SMTP_USER"]
    smtp_password = os.environ["SMTP_PASS"]  # Use an app password or API token

    context = ssl.create_default_context()

    with smtplib.SMTP(smtp_server, smtp_port, timeout=10) as server:
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(smtp_user, smtp_password)
        server.send_message(msg)

alertCheckFunction()