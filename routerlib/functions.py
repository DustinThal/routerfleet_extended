import base64
import logging
from io import StringIO

import re
import paramiko
import telnetlib

logger = logging.getLogger(__name__)


def get_router_features(router_type):
    if router_type in ['openwrt', 'routeros', 'routeros-branded', 'ubiquiti-airos']:
        return ['backup', 'reverse_monitoring', 'ssh', 'ssh_key']
    else:
        return []


def get_router_backup_file_extension(router_type):
    if router_type == 'routeros' or router_type == 'routeros-branded':
        return {'text': 'rsc', 'binary': 'backup'}
    elif router_type == 'openwrt':
        return {'text': 'txt', 'binary': 'tar.gz'}
    elif router_type == 'ubiquiti-airos':
        return {'text': 'cfg', 'binary': None}
    else:
        return {'text': 'txt', 'binary': 'bin'}


def gen_backup_name(router_backup):
    return f'routerfleet-backup-{router_backup.id}-{router_backup.schedule_type}-{router_backup.created.strftime("%Y-%m-%d_%H-%M")}'


def load_private_key_from_string(key_str):
    key_types = [
        paramiko.RSAKey,
        paramiko.ECDSAKey,
        paramiko.Ed25519Key,
    ]
    for key_type in key_types:
        try:
            key_file_obj = StringIO(key_str)
            return key_type.from_private_key(key_file_obj)
        except paramiko.ssh_exception.SSHException:
            continue
    return None


def format_ssh_host_key(host_key):
    """A paramiko host key as the string Router.ssh_host_key stores."""
    if host_key is None:
        return None
    return f'{host_key.get_name()} {host_key.get_base64()}'


def parse_ssh_host_key(value):
    """The paramiko key behind a stored "type base64" string, or None."""
    if not value:
        return None
    try:
        key_type, key_base64 = value.strip().split(None, 1)
        return paramiko.PKey.from_type_string(key_type, base64.b64decode(key_base64))
    except Exception as e:
        logger.warning(f'Could not read the stored SSH host key "{value[:32]}...": {e}')
        return None


def ssh_host_key_lookup_name(address, port):
    """The name paramiko looks a host key up under.

    Same rule SSHClient.connect() uses: a non-standard port is part of the name.
    """
    if int(port) == 22:
        return address
    return f'[{address}]:{port}'


def connect_to_ssh(address, port, username, password, sshkey=None, expected_host_key=None,
                   return_host_key=False):
    """Open an SSH connection, optionally pinning the device's host key.

    expected_host_key is the stored "type base64" value of the router. When it is
    given, a mismatch is refused (RejectPolicy) instead of trusted. When it is
    empty - the first time a device is reached - AutoAddPolicy is used and the
    key the device presents is captured, so the caller can pin it.

    Existing callers keep receiving the SSHClient. New callers can ask for a
    (client, captured_key) tuple with return_host_key=True. The captured key is
    also put on the client as .routerfleet_host_key.
    """
    ssh_client = paramiko.SSHClient()
    if expected_host_key:
        expected_key = parse_ssh_host_key(expected_host_key)
        if expected_key is None:
            # Fail closed: a value we cannot read must not silently turn into
            # "trust anything this device presents".
            raise paramiko.SSHException('The stored SSH host key could not be read')
        ssh_client.get_host_keys().add(
            ssh_host_key_lookup_name(address, port), expected_key.get_name(), expected_key)
        ssh_client.set_missing_host_key_policy(paramiko.RejectPolicy())
    else:
        ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    try:
        if sshkey:
            private_key = load_private_key_from_string(sshkey.private_key)
            ssh_client.connect(address, port=port, username=username, pkey=private_key, look_for_keys=False, timeout=10, banner_timeout=10, auth_timeout=15, allow_agent=False)
        else:
            ssh_client.connect(address, port=port, username=username, password=password, look_for_keys=False, timeout=10, banner_timeout=10, auth_timeout=15, allow_agent=False)
    except Exception:
        ssh_client.close()
        raise

    captured_host_key = None
    try:
        captured_host_key = format_ssh_host_key(ssh_client.get_transport().get_remote_server_key())
    except Exception as e:
        logger.warning(f'Could not capture the SSH host key of {address}: {e}')
    ssh_client.routerfleet_host_key = captured_host_key

    if return_host_key:
        return ssh_client, captured_host_key
    return ssh_client


def connect_to_router_ssh(router):
    """Connect to a Router and pin its host key the first time it is seen.

    The key is written back to the Router only when none is stored yet; a stored
    key is never replaced automatically, because doing so would defeat the pin.
    """
    ssh_client, captured_host_key = connect_to_ssh(
        router.address, router.port, router.username, router.password, router.ssh_key,
        expected_host_key=router.ssh_host_key, return_host_key=True)
    if captured_host_key and not router.ssh_host_key:
        router.ssh_host_key = captured_host_key
        router.save(update_fields=['ssh_host_key'])
    return ssh_client


def test_authentication(router_type, address, port, username, password, sshkey=None,
                        expected_host_key=None):
    router_features = get_router_features(router_type)
    if 'ssh' in router_features:
        connection_type = 'ssh'
    elif 'telnet' in router_features:
        connection_type = 'telnet'
    else:
        return False, 'Router type not supported'

    if connection_type == 'ssh':
        return test_ssh_authentication(router_type, address, port, username, password, sshkey,
                                       expected_host_key=expected_host_key)
    elif connection_type == 'telnet':
        return test_telnet_authentication(address, username, password, sshkey=None)


def test_ssh_authentication(router_type, address, port, username, password, sshkey=None,
                            expected_host_key=None):
    try:
        ssh_client = connect_to_ssh(address, port, username, password, sshkey,
                                    expected_host_key=expected_host_key)
        if router_type == 'routeros' or router_type == 'routeros-branded':
            stdin, stdout, stderr = ssh_client.exec_command('/system resource print')
            output = stdout.read().decode()
            if router_type == 'routeros':
                if 'platform: MikroTik' in output:
                    result = True, 'Success: MikroTik device confirmed'
                else:
                    result = False, 'Device is not MikroTik'
            else:
                if 'platform: MikroTik' in output:
                    result = False, 'Device is not branded. Please select Mikrotik (RouterOS)'
                elif 'platform: ' in output:
                    result = True, 'Success: MikroTik branded device confirmed'
                else:
                    result = False, 'Device is not MikroTik'

        elif router_type == 'openwrt':
            stdin, stdout, stderr = ssh_client.exec_command('ubus call system board')
            output = stdout.read().decode()
            if 'OpenWrt' in output:
                result = True, 'Success: OpenWRT device confirmed'
            else:
                result = False, 'Device is not OpenWRT'

        elif router_type == 'ubiquiti-airos':
            stdin, stdout, stderr = ssh_client.exec_command('cat /etc/version')
            output = stdout.read().decode().strip()
            if re.match(r'^[A-Z]{2}\.v\d.*$', output):
                result = True, f'Success: Ubiquiti airOS device confirmed ({output})'
            else:
                result = False, 'Device is not airOS'

        else:
            result = False, 'Unsupported device type'

        ssh_client.close()
        return result
    except Exception as e:
        return False, str(e)


def test_telnet_authentication(address, username, password, sshkey=None):
    try:
        tn = telnetlib.Telnet(address)
        tn.read_until(b"login: ")
        tn.write(username.encode('ascii') + b"\n")
        tn.read_until(b"Password: ")
        tn.write(password.encode('ascii') + b"\n")
        tn.write(b"exit\n")
        tn.close()
        return True, 'Success'
    except Exception as e:
        print(f"Telnet connection failed: {e}")
        return False, str(e)
