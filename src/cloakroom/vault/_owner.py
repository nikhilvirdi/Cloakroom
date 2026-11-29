"""Private per-user vault location and process ownership."""

from __future__ import annotations

import os
import stat
import sys
from importlib import import_module
from pathlib import Path
from typing import BinaryIO

from cloakroom.errors import VaultError

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl
    import pwd


def _profile_directory() -> Path:
    if sys.platform == "win32":
        shell = import_module("win32com.shell.shell")
        shellcon = import_module("win32com.shell.shellcon")
        return Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, 0, 0)) / "CloakroomVault"
    else:
        return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".cloakroom-vault"


def _windows_sid() -> object:
    security = import_module("win32security")
    api = import_module("win32api")
    token = security.OpenProcessToken(api.GetCurrentProcess(), security.TOKEN_QUERY)
    try:
        user, _ = security.GetTokenInformation(token, security.TokenUser)
        return user
    finally:
        token.Close()


def _create_private_directory(path: Path) -> None:
    try:
        if sys.platform != "win32":
            path.mkdir(mode=0o700)
            return
        security = import_module("win32security")
        file = import_module("win32file")
        rights = import_module("ntsecuritycon")
        attributes = import_module("pywintypes").SECURITY_ATTRIBUTES()
        dacl = security.ACL()
        dacl.AddAccessAllowedAceEx(
            security.ACL_REVISION,
            security.OBJECT_INHERIT_ACE | security.CONTAINER_INHERIT_ACE,
            rights.FILE_ALL_ACCESS,
            _windows_sid(),
        )
        attributes.SECURITY_DESCRIPTOR.SetSecurityDescriptorDacl(True, dacl, False)
        attributes.SECURITY_DESCRIPTOR.SetSecurityDescriptorControl(
            security.SE_DACL_PROTECTED, security.SE_DACL_PROTECTED
        )
        file.CreateDirectory(str(path), attributes)
    except FileExistsError:
        pass
    except Exception as error:
        # CreateDirectory reports an existing name through a native exception on Windows.
        if sys.platform != "win32" or getattr(error, "winerror", None) != 183:
            raise


def _check_private(path: Path, *, directory: bool = False) -> None:
    status = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(status.st_mode) or (not directory and status.st_nlink != 1):
        raise VaultError() from None
    if sys.platform != "win32":
        if status.st_uid != os.getuid() or stat.S_IMODE(status.st_mode) & 0o077:
            raise VaultError() from None
        return

    if status.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise VaultError() from None
    security = import_module("win32security")
    descriptor = security.GetNamedSecurityInfo(
        str(path),
        security.SE_FILE_OBJECT,
        security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
    )
    user = _windows_sid()
    dacl = descriptor.GetSecurityDescriptorDacl()
    if (
        descriptor.GetSecurityDescriptorOwner() != user
        or dacl is None
        or dacl.GetAceCount() != 1
        or dacl.GetAce(0)[0][0] != security.ACCESS_ALLOWED_ACE_TYPE
        or dacl.GetAce(0)[2] != user
        or (
            directory
            and not descriptor.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
        )
    ):
        raise VaultError() from None


def _take_owner(directory: Path) -> BinaryIO:
    _create_private_directory(directory)
    _check_private(directory, directory=True)
    path = directory / "owner.lock"
    with_fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    lock = os.fdopen(with_fd, "r+b")
    try:
        _check_private(path)
        if sys.platform == "win32":
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        lock.close()
        raise
    return lock
