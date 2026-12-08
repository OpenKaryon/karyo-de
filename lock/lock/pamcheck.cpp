// SPDX-License-Identifier: GPL-3.0-or-later
#include "pamcheck.h"
#include "desktopsettings.h"
#include <QProcess>
#include <QProcessEnvironment>
#include <pwd.h>
#include <sys/stat.h>
#include <sys/ioctl.h>
#include <linux/fscrypt.h>
#include <fcntl.h>
#include <unistd.h>

#include <QCoreApplication>
#include <QPointer>
#include <QThread>

#include <security/pam_appl.h>

#include <cstdlib>
#include <cstring>

namespace {

// Never log credentials. PAM owns successful replies and clears them later.
int converse(int count, const pam_message **messages, pam_response **responses, void *data)
{
    if (count <= 0 || count > PAM_MAX_NUM_MSG || !messages || !responses || !data)
        return PAM_CONV_ERR;
    *responses = nullptr;
    auto *replies = static_cast<pam_response *>(std::calloc(size_t(count), sizeof(pam_response)));
    if (!replies)
        return PAM_BUF_ERR;
    for (int i = 0; i < count; ++i) {
        const int style = messages[i] ? messages[i]->msg_style : -1;
        if (style == PAM_PROMPT_ECHO_OFF || style == PAM_PROMPT_ECHO_ON) {
            replies[i].resp = strdup(static_cast<const char *>(data));
            if (replies[i].resp)
                continue;
        } else if (style == PAM_TEXT_INFO || style == PAM_ERROR_MSG) {
            continue;
        }
        for (int j = 0; j <= i; ++j) {
            if (replies[j].resp) {
                explicit_bzero(replies[j].resp, std::strlen(replies[j].resp));
                std::free(replies[j].resp);
            }
        }
        std::free(replies);
        return PAM_CONV_ERR;
    }
    *responses = replies;
    return PAM_SUCCESS;
}

// A retained workspace can already have an unlocked home. Authenticate through
// PAM regardless, then inspect the actual account's v2 policy and kernel key.
// fscrypt unlock exits nonzero for an already unlocked directory.
bool encryptedHomeOpen(const passwd *account)
{
    const int fd = open(account->pw_dir, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return false;
    struct stat identity {};
    fscrypt_get_policy_ex_arg policy {};
    policy.policy_size = sizeof(policy.policy);
    fscrypt_get_key_status_arg key {};
    bool present = false;
    if (fstat(fd, &identity) == 0 && identity.st_uid == getuid()
        && ioctl(fd, FS_IOC_GET_ENCRYPTION_POLICY_EX, &policy) == 0
        && policy.policy.version == FSCRYPT_POLICY_V2) {
        key.key_spec.type = FSCRYPT_KEY_SPEC_TYPE_IDENTIFIER;
        std::memcpy(key.key_spec.u.identifier, policy.policy.v2.master_key_identifier,
                    FSCRYPT_KEY_IDENTIFIER_SIZE);
        present = ioctl(fd, FS_IOC_GET_ENCRYPTION_KEY_STATUS, &key) == 0
            && key.status == FSCRYPT_KEY_STATUS_PRESENT;
    }
    close(fd);
    return present;
}

bool authenticate(const QByteArray &service, const QByteArray &user, QByteArray &password)
{
    pam_conv conversation{converse, password.data()};
    pam_handle_t *handle = nullptr;
    int status = pam_start(service.constData(), user.constData(), &conversation, &handle);
    if (status == PAM_SUCCESS)
        status = pam_authenticate(handle, 0);
    if (status == PAM_SUCCESS)
        status = pam_acct_mgmt(handle, 0);
    if (status == PAM_SUCCESS)
        pam_setcred(handle, PAM_REFRESH_CRED);
    if (handle)
        pam_end(handle, status);
    // pam_fscrypt's login/password stack maintains the login protector, but
    // its session hook is not usable in every unprivileged screen locker.
    // Unlock as this actual account with the maintained CLI, without opening
    // another logind session or giving the locker additional privileges.
    const auto policy = Karyo::Accounts::DesktopSettings::load(QString::fromLocal8Bit(user));
    if (status == PAM_SUCCESS && !policy.valid())
        status = PAM_SERVICE_ERR;
    if (status == PAM_SUCCESS && policy.homeEncryption() == QLatin1String("fscrypt")) {
        const passwd *account = getpwuid(getuid());
        struct stat binary {};
        if (!account || user != account->pw_name || lstat("/usr/bin/fscrypt", &binary) != 0
            || !S_ISREG(binary.st_mode) || binary.st_uid != 0 || (binary.st_mode & 0022)) {
            status = PAM_SERVICE_ERR;
        } else if (!encryptedHomeOpen(account)) {
            QProcess unlock;
            QProcessEnvironment environment;
            environment.insert(QStringLiteral("PATH"), QStringLiteral("/usr/sbin:/usr/bin:/sbin:/bin"));
            environment.insert(QStringLiteral("LANG"), QStringLiteral("C.UTF-8"));
            unlock.setProcessEnvironment(environment);
            unlock.setStandardOutputFile(QProcess::nullDevice());
            unlock.setStandardErrorFile(QProcess::nullDevice());
            unlock.start(QStringLiteral("/usr/bin/fscrypt"), {QStringLiteral("unlock"),
                QString::fromLocal8Bit(account->pw_dir), QStringLiteral("--quiet")});
            if (unlock.waitForStarted(3000)) {
                unlock.write(password);
                unlock.write("\n");
                unlock.closeWriteChannel();
                if (!unlock.waitForFinished(30000)) {
                    unlock.kill();
                    unlock.waitForFinished(3000);
                    status = PAM_SERVICE_ERR;
                } else if (unlock.exitStatus() != QProcess::NormalExit || unlock.exitCode() != 0
                           || !encryptedHomeOpen(account)) {
                    status = PAM_SERVICE_ERR;
                }
            } else {
                status = PAM_SERVICE_ERR;
            }
        }
    }
    explicit_bzero(password.data(), size_t(password.size()));
    return status == PAM_SUCCESS;
}

} // namespace

PamCheck::PamCheck(const QString &service, QObject *parent)
    : QObject(parent)
    , m_service(service.toUtf8())
{
}

void PamCheck::check(const QString &user, const QString &password)
{
    const QByteArray service = m_service;
    const QByteArray name = user.toLocal8Bit();
    QByteArray secret = password.toUtf8();
    QPointer<PamCheck> self(this);
    QThread *thread = QThread::create([self, service, name, secret = std::move(secret)]() mutable {
        const bool ok = authenticate(service, name, secret);
        QMetaObject::invokeMethod(
            qApp, [self, ok] {
                if (self)
                    Q_EMIT self->finished(ok);
            },
            Qt::QueuedConnection);
    });
    connect(thread, &QThread::finished, thread, &QObject::deleteLater);
    thread->start();
}
