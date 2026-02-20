import os
import re
import subprocess
import platform
import random
import traceback
import sys
from flask import Flask, render_template, jsonify, request

app = Flask(__name__)

# Windows Registry path for network adapters
REG_PATH = r"SYSTEM\CurrentControlSet\Control\Class\{4D36E972-E325-11CE-BFC1-08002BE10318}"

def is_admin():
    if is_windows():
        import ctypes
        try:
            return ctypes.windll.shell32.IsUserAnAdmin()
        except:
            return False
    else:
        return os.getuid() == 0

def is_windows():
    return platform.system() == "Windows"

def get_adapters():
    """Returns a list of network adapters based on the OS."""
    adapters = []
    if is_windows():
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_PATH) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    subkey_name = winreg.EnumKey(key, i)
                    if not re.match(r"\d{4}", subkey_name):
                        continue
                    
                    with winreg.OpenKey(key, subkey_name) as subkey:
                        try:
                            driver_desc, _ = winreg.QueryValueEx(subkey, "DriverDesc")
                            try:
                                net_address, _ = winreg.QueryValueEx(subkey, "NetworkAddress")
                            except FileNotFoundError:
                                net_address = "Not Set"
                            
                            adapters.append({
                                "id": subkey_name,
                                "name": driver_desc,
                                "current_mac": net_address,
                                "os_name": driver_desc,
                                "instance_id": winreg.QueryValueEx(subkey, "NetCfgInstanceId")[0] if "NetCfgInstanceId" in [winreg.EnumValue(subkey, j)[0] for j in range(winreg.QueryInfoKey(subkey)[1])] else None
                            })
                        except Exception:
                            continue
        except Exception as e:
            print(f"Error reading Windows registry: {e}")
    else:
        # Linux Implementation
        try:
            # Using ip link show
            result = subprocess.run(["ip", "link", "show"], capture_output=True, text=True)
            # Parse ip link output
            # 2: enp0s3: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000
            #    link/ether 08:00:27:8e:70:3e brd ff:ff:ff:ff:ff:ff
            lines = result.stdout.split('\n')
            for i in range(len(lines)):
                if re.match(r"^\d+: ", lines[i]):
                    name = lines[i].split(': ')[1].split(':')[0]
                    mac = "Unknown"
                    if i + 1 < len(lines) and "link/ether" in lines[i+1]:
                        mac = lines[i+1].split("link/ether ")[1].split(" ")[0]
                    
                    adapters.append({
                        "id": name,
                        "name": name,
                        "current_mac": mac,
                        "os_name": name
                    })
        except Exception as e:
            print(f"Error reading Linux interfaces: {e}")
            
    return adapters

def change_mac_os(adapter_id, adapter_name, new_mac):
    """Updates the MAC address based on OS."""
    new_mac = new_mac.upper().replace(':', '').replace('-', '')
    
    if is_windows():
        import winreg
        try:
            # Update Registry
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_PATH + "\\" + adapter_id, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "NetworkAddress", 0, winreg.REG_SZ, new_mac)
            
            # Restart Adapter
            success, error = restart_adapter_windows(adapter_name)
            return success, error
        except Exception as e:
            return False, f"Registry error: {e}"
    else:
        # Linux Implementation
        try:
            # Format mac with colons for ip command
            formatted_mac = ":".join(re.findall('..', new_mac))
            subprocess.run(["sudo", "ip", "link", "set", "dev", adapter_id, "down"], check=True)
            subprocess.run(["sudo", "ip", "link", "set", "dev", adapter_id, "address", formatted_mac], check=True)
            subprocess.run(["sudo", "ip", "link", "set", "dev", adapter_id, "up"], check=True)
            return True, None
        except Exception as e:
            return False, str(e)

def restore_mac_os(adapter_id, adapter_name):
    """Restores the original MAC address."""
    if is_windows():
        import winreg
        try:
            # Delete Registry Key
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_PATH + "\\" + adapter_id, 0, winreg.KEY_SET_VALUE) as key:
                try:
                    winreg.DeleteValue(key, "NetworkAddress")
                except FileNotFoundError:
                    pass # Already restored
            
            # Restart Adapter
            success, error = restart_adapter_windows(adapter_name)
            return success, error
        except Exception as e:
            return False, f"Registry error: {e}"
    else:
        # Linux Implementation: Try to find permanent address
        try:
            # Use ethtool to find permanent MAC
            result = subprocess.run(["ethtool", "-P", adapter_id], capture_output=True, text=True)
            if result.returncode == 0:
                perm_mac = result.stdout.split("Permanent address: ")[1].strip()
                return change_mac_os(adapter_id, adapter_name, perm_mac)
            else:
                return False, "Could not find permanent MAC address via ethtool."
        except Exception as e:
            return False, str(e)

def restart_adapter_windows(adapter_name):
    """Restarts the Windows adapter using PowerShell."""
    try:
        # Try finding by InterfaceDescription first, then by DriverDesc
        powershell_script = f"""
        $adapter = Get-NetAdapter | Where-Object {{ $_.InterfaceDescription -like "*{adapter_name}*" -or $_.DriverDescription -like "*{adapter_name}*" }}
        if ($adapter) {{
            $adapter | Disable-NetAdapter -Confirm:$false
            $adapter | Enable-NetAdapter -Confirm:$false
            echo "SUCCESS:$($adapter.Name)"
        }} else {{
            echo "ERROR:Adapter not found"
        }}
        """
        result = subprocess.run(["powershell", "-Command", powershell_script], capture_output=True, text=True)
        print(f"PS Output: {result.stdout}")
        print(f"PS Error: {result.stderr}")
        
        if "SUCCESS:" in result.stdout:
            return True, None
        else:
            return False, f"PowerShell Error: {result.stdout.strip() or result.stderr.strip()}"
    except Exception as e:
        traceback.print_exc()
        return False, str(e)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/adapters', methods=['GET'])
def list_adapters():
    return jsonify(get_adapters())

@app.route('/api/change-mac', methods=['POST'])
def change_mac():
    data = request.json
    adapter_id = data.get('id')
    adapter_name = data.get('name')
    new_mac = data.get('new_mac')
    
    if not re.match(r"^[0-9A-Fa-f:]{12,17}$", new_mac):
        return jsonify({"success": False, "error": "Invalid MAC format"}), 400
        
    success, error = change_mac_os(adapter_id, adapter_name, new_mac)
    if success:
        return jsonify({"success": True})
    else:
        return jsonify({"success": False, "error": error}), 500

@app.route('/api/restore-mac', methods=['POST'])
def restore_mac():
    data = request.json
    adapter_id = data.get('id')
    adapter_name = data.get('name')
    
    success, error = restore_mac_os(adapter_id, adapter_name)
    if success:
        return jsonify({"success": True})
    else:
        return jsonify({"success": False, "error": error}), 500

@app.route('/api/status', methods=['GET'])
def get_status():
    return jsonify({
        "is_admin": is_admin(),
        "os": platform.system()
    })

@app.errorhandler(Exception)
def handle_exception(e):
    traceback.print_exc()
    return jsonify({"success": False, "error": str(e)}), 500

if __name__ == '__main__':
    if not is_admin():
        print("!" * 50)
        print("WARNING: Application is NOT running as Administrator/Sudo!")
        print("Registry and Interface operations will likely fail.")
        print("!" * 50)
        
    # Ensure templates and static folders exist
    os.makedirs('templates', exist_ok=True)
    os.makedirs('static/css', exist_ok=True)
    app.run(debug=True, host='0.0.0.0', port=5000)
