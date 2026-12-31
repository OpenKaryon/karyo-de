// SPDX-License-Identifier: GPL-3.0-or-later
#include "remotesession.h"
#include <QHostAddress>
#include <QHostInfo>
#include <QMutex>
#include <QMutexLocker>
#include <QSet>
#include <QThread>
#include <QVector>
#include <rfb/rfbclient.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <QFile>
#include <QRegularExpression>
#include <QStandardPaths>
#include <unistd.h>
#include <fcntl.h>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <atomic>
#include <utility>

namespace {
int clientTag;
thread_local QString *currentError = nullptr;
void clientError(const char *format, ...) {
    if (!currentError) return;
    char text[1024];
    va_list arguments;
    va_start(arguments, format);
    vsnprintf(text, sizeof(text), format, arguments);
    va_end(arguments);
    const auto value = QString::fromUtf8(text).trimmed();
    if (!value.isEmpty()) *currentError = value;
}
void clientLog(const char *, ...) {}

bool privateDirectory(const QByteArray &path) {
    struct stat value{};
    return ::lstat(path.constData(), &value) == 0 && S_ISDIR(value.st_mode)
        && value.st_uid == ::getuid() && (value.st_mode & 0777) == 0700;
}

bool connectLocal(rfbClient *client, const QString &name) {
    const auto runtime = QFile::encodeName(QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation));
    const auto directory = runtime + "/karyo-remote-" + name.toLatin1();
    const auto path = directory + "/display";
    sockaddr_un addr{};
    if (!runtime.startsWith('/') || !privateDirectory(runtime) || !privateDirectory(directory)
        || size_t(path.size()) >= sizeof(addr.sun_path)) return false;
    addr.sun_family = AF_UNIX;
    std::memcpy(addr.sun_path, path.constData(), path.size());
    const int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return false;
    ucred peer{};
    socklen_t len = sizeof(peer);
    if (::connect(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) != 0
        || ::getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &len) != 0
        || len != sizeof(peer) || peer.uid != ::getuid()) {
        ::close(fd);
        return false;
    }
    client->sock = fd;
    return true;
}
}

class RfbWorker final : public QThread {
public:
    struct Input {
        enum Kind { Pointer, Key, Release, Clipboard } kind;
        QPoint position;
        quint32 symbol = 0;
        int buttons = 0;
        bool down = false;
        QByteArray text;
    };
    RfbWorker(RemoteSession *owner, quint64 epoch, RemoteOptions options, QString address)
        : QThread(owner), owner(owner), epoch(epoch), options(std::move(options)), address(std::move(address)) {}
    void cancel() {
        cancelled.store(true);
        QMutexLocker lock(&socketMutex);
        // This is a pinned duplicate, never a possibly reused library FD.
        if (cancelSocket >= 0) ::shutdown(cancelSocket, SHUT_RDWR);
    }
    bool enqueue(Input input) {
        QMutexLocker lock(&inputMutex);
        if (cancelled.load() || inputOverflow) return false;
        if (input.kind == Input::Pointer && !inputs.isEmpty()
                && inputs.last().kind == Input::Pointer && inputs.last().buttons == input.buttons) {
            inputs.last() = std::move(input);
        } else if (inputs.size() < 1024) {
            inputs.append(std::move(input));
        } else {
            inputOverflow = true;
            return false;
        }
        return true;
    }
    QImage takeFrame() {
        QMutexLocker lock(&frameMutex);
        QImage result;
        result.swap(pendingFrame);
        framePending = false;
        return result;
    }
    QString error;
private:
    static RfbWorker *self(rfbClient *client) {
        return static_cast<RfbWorker *>(rfbClientGetClientData(client, &clientTag));
    }
    static rfbBool allocate(rfbClient *client) {
        auto *worker = self(client);
        const qint64 pixels = qint64(client->width) * client->height;
        if (client->width <= 0 || client->height <= 0 || client->width > 16384
                || client->height > 16384 || pixels > 16 * 1024 * 1024) {
            worker->error = RemoteSession::tr("The remote screen is too large to display.");
            return FALSE;
        }
        worker->frame = QImage(client->width, client->height, QImage::Format_RGB32);
        if (worker->frame.isNull()) return FALSE;
        worker->frame.fill(Qt::black);
        client->frameBuffer = worker->frame.bits();
        return TRUE;
    }
    static char *password(rfbClient *client) {
        return ::strdup(self(client)->options.password.toUtf8().constData());
    }
    static rfbCredential *credential(rfbClient *client, int type) {
        auto *result = static_cast<rfbCredential *>(std::calloc(1, sizeof(rfbCredential)));
        if (!result) return nullptr;
        if (type == rfbCredentialTypeUser) {
            result->userCredential.username = ::strdup(self(client)->options.username.toUtf8().constData());
            result->userCredential.password = password(client);
        } else if (type == rfbCredentialTypeX509) {
            result->x509Credential.x509CACertFile = ::strdup("/etc/ssl/certs/ca-certificates.crt");
        } else {
            std::free(result);
            return nullptr;
        }
        return result;
    }
    static void frameComplete(rfbClient *client) {
        auto *worker = self(client);
        if (worker->cancelled.load()) return;
        // The library keeps writing into worker->frame, so publish a deep copy.
        // Only the newest one waits for the owner; a replaced copy is freed
        // after the lock is released.
        QImage latest = worker->frame.copy();
        if (latest.isNull()) return;
        // The RFB padding byte can be zero. Qt RGB32 requires opaque pixels,
        // including when a scaled window is composited on a translucent surface.
        auto *pixels = reinterpret_cast<QRgb *>(latest.bits());
        for (qsizetype i = 0, count = latest.sizeInBytes() / sizeof(QRgb); i < count; ++i)
            pixels[i] |= 0xff000000u;
        QMutexLocker lock(&worker->frameMutex);
        worker->pendingFrame.swap(latest);
        if (worker->framePending) return;
        worker->framePending = true;
        QMetaObject::invokeMethod(worker->owner, [worker, owner=worker->owner, epoch=worker->epoch] {
            owner->publishFrame(worker, epoch);
        }, Qt::QueuedConnection);
    }
    static void clipboard(rfbClient *client, const char *text, int length) {
        auto *worker = self(client);
        if (!worker->options.shareClipboard || length < 0 || length > 1024 * 1024) return;
        // Extended clipboard text includes the protocol's terminating NUL.
        if (length && text[length - 1] == '\0') --length;
        const auto value = QString::fromUtf8(text, length);
        QMetaObject::invokeMethod(worker->owner, [owner=worker->owner, epoch=worker->epoch, value] {
            if (owner->m_epoch == epoch && owner->m_state == RemoteSession::State::Connected)
                Q_EMIT owner->clipboardReceived(value);
        }, Qt::QueuedConnection);
    }
    static void legacyClipboard(rfbClient *client, const char *text, int length) {
        if (length < 0 || length > 1024 * 1024) return;
        const auto utf8 = QString::fromLatin1(text, length).toUtf8();
        clipboard(client, utf8.constData(), utf8.size());
    }
    bool sendInputs(rfbClient *client) {
        QVector<Input> pending;
        {
            QMutexLocker lock(&inputMutex);
            if (inputOverflow) {
                error = RemoteSession::tr("Remote input is busy. Reconnect to continue.");
                return false;
            }
            pending.swap(inputs);
        }
        for (const auto &input : pending) {
            if (options.viewOnly && input.kind != Input::Clipboard) continue;
            bool okay = true;
            if (input.kind == Input::Pointer) {
                lastPosition = input.position;
                okay = SendPointerEvent(client, qBound(0, input.position.x(), client->width - 1),
                    qBound(0, input.position.y(), client->height - 1), input.buttons);
            } else if (input.kind == Input::Key) {
                okay = SendKeyEvent(client, input.symbol, input.down);
                if (input.down) pressed.insert(input.symbol);
                else pressed.remove(input.symbol);
            } else if (input.kind == Input::Release) {
                for (auto symbol : std::as_const(pressed)) okay &= SendKeyEvent(client, symbol, FALSE);
                pressed.clear();
                okay &= SendPointerEvent(client, lastPosition.x(), lastPosition.y(), 0);
            } else if (input.kind == Input::Clipboard && options.shareClipboard) {
                auto text = input.text;
                okay = SendClientCutTextUTF8(client, text.data(), text.size());
                if (!okay) {
                    text = QString::fromUtf8(input.text).toLatin1();
                    okay = SendClientCutText(client, text.data(), text.size());
                }
            }
            if (!okay) return false;
        }
        return true;
    }
    void run() override {
        static std::once_flag logs;
        std::call_once(logs, [] { rfbClientErr = clientError; rfbClientLog = clientLog; });
        currentError = &error;
        rfbClient *client = rfbGetClient(8, 3, 4);
        if (!client) { currentError = nullptr; return; }
        rfbClientSetClientData(client, &clientTag, this);
        client->connectTimeout = 5;
        client->readTimeout = 5;
        client->serverPort = options.port;
        client->canHandleNewFBSize = TRUE;
        client->appData.shareDesktop = TRUE;
        client->appData.viewOnly = options.viewOnly;
        client->format.redShift = 16;
        client->format.greenShift = 8;
        client->format.blueShift = 0;
        client->MallocFrameBuffer = allocate;
        client->FinishedFrameBufferUpdate = frameComplete;
        client->GetPassword = password;
        client->GetCredential = credential;
        client->GotXCutText = legacyClipboard;
        client->GotXCutTextUTF8 = clipboard;
        bool initialized = false;
        if (!cancelled.load() && (options.localDisplay.isEmpty()
                ? ConnectToRFBServer(client, address.toLatin1().constData(), options.port)
                : connectLocal(client, options.localDisplay))) {
            const int descriptorFlags = ::fcntl(client->sock, F_GETFD);
            const bool privateSocket = descriptorFlags >= 0
                && ::fcntl(client->sock, F_SETFD, descriptorFlags | FD_CLOEXEC) == 0;
            if (!privateSocket) error = RemoteSession::tr("Could not prepare the connection socket.");
            {
                QMutexLocker lock(&socketMutex);
                cancelSocket = ::fcntl(client->sock, F_DUPFD_CLOEXEC, 3);
            }
            std::free(client->serverHost);
            client->serverHost = ::strdup(options.host.toUtf8().constData());
            // The public initializer can use an already connected socket. Keep
            // the original hostname for authentication and TLS verification.
            client->listenSpecified = TRUE;
            if (!cancelled.load() && cancelSocket >= 0 && privateSocket) {
                initialized = rfbInitClient(client, nullptr, nullptr);
                if (!initialized) client = nullptr; // Init cleans up on failure.
            }
        }
        if (initialized && !cancelled.load()) {
            QMetaObject::invokeMethod(owner, [owner=owner, epoch=epoch] {
                if (owner->m_epoch == epoch && owner->m_state == RemoteSession::State::Connecting)
                    owner->setState(RemoteSession::State::Connected, RemoteSession::tr("Connected"));
            }, Qt::QueuedConnection);
            while (!cancelled.load()) {
                if (!sendInputs(client)) break;
                const int ready = WaitForMessage(client, 100000);
                if (ready < 0 || (ready > 0 && !HandleRFBServerMessage(client))) break;
            }
        }
        if (client) rfbClientCleanup(client);
        {
            QMutexLocker lock(&socketMutex);
            if (cancelSocket >= 0) ::close(cancelSocket);
            cancelSocket = -1;
        }
        options.password.fill(QChar());
        currentError = nullptr;
    }
    RemoteSession *owner;
    quint64 epoch;
    RemoteOptions options;
    QString address;
    QImage frame;
    QImage pendingFrame;
    QMutex frameMutex;
    QMutex inputMutex;
    QMutex socketMutex;
    QVector<Input> inputs;
    QSet<quint32> pressed;
    QPoint lastPosition;
    int cancelSocket = -1;
    bool framePending = false;
    bool inputOverflow = false;
    std::atomic<bool> cancelled{false};
};

RemoteSession::RemoteSession(QObject *parent) : QObject(parent) {}
RemoteSession::~RemoteSession() {
    if (m_lookup >= 0) QHostInfo::abortHostLookup(m_lookup);
    if (m_worker) {
        m_worker->cancel();
        m_worker->wait();
    }
}
void RemoteSession::setState(State state, const QString &message) {
    m_state = state;
    m_message = message;
    Q_EMIT stateChanged();
}
bool RemoteSession::start(const RemoteOptions &options) {
    if (active() || options.host.trimmed().isEmpty() || options.host.size() > 253 || !options.port) return false;
    for (QChar c : options.host) if (!c.isPrint() || c.isSpace() || QStringLiteral("/@?#").contains(c)) return false;
    if (!options.localDisplay.isEmpty()) {
        static const QRegularExpression name(QStringLiteral("\\A[A-Za-z0-9_-]{1,32}\\z"));
        if (!name.match(options.localDisplay).hasMatch() || options.shareClipboard
            || !options.username.isEmpty() || !options.password.isEmpty()) return false;
        m_shareClipboard = false;
        launchWorker(options, QString(), ++m_epoch);
        return true;
    }
    const auto epoch = ++m_epoch;
    m_shareClipboard = options.shareClipboard;
    m_lookup = QHostInfo::lookupHost(options.host, this, [this, epoch, options](const QHostInfo &host) {
        if (epoch != m_epoch) return;
        m_lookup = -1;
        if (host.error() != QHostInfo::NoError || host.addresses().isEmpty()) {
            setState(State::Error, tr("Could not find the computer: %1").arg(host.errorString()));
            Q_EMIT stopped();
            return;
        }
        auto address = host.addresses().first();
        for (const auto &candidate : host.addresses())
            if (candidate.protocol() == QAbstractSocket::IPv4Protocol) { address = candidate; break; }
        launchWorker(options, address.toString(), epoch);
    });
    setState(State::Resolving, tr("Looking up the remote computer…"));
    return true;
}
void RemoteSession::launchWorker(const RemoteOptions &options, const QString &address, quint64 epoch) {
    auto *worker = new RfbWorker(this, epoch, options, address);
    m_worker = worker;
    connect(worker, &QThread::finished, this, [this, worker, epoch] {
        if (epoch == m_epoch && m_worker == worker) {
            const bool requested = m_state == State::Stopping;
            m_worker = nullptr;
            setState(requested ? State::Idle : State::Error, requested ? tr("Disconnected")
                : tr("Connection ended: %1").arg(worker->error.isEmpty()
                    ? tr("Check the address, password and remote server, then reconnect.") : worker->error));
            Q_EMIT stopped();
        }
        worker->deleteLater();
    });
    setState(State::Connecting, tr("Connecting…"));
    worker->start();
}
void RemoteSession::stop() {
    if (m_lookup >= 0) {
        QHostInfo::abortHostLookup(m_lookup);
        m_lookup = -1;
        ++m_epoch;
        setState(State::Idle, tr("Disconnected"));
        Q_EMIT stopped();
    } else if (m_worker) {
        setState(State::Stopping, tr("Disconnecting…"));
        m_worker->cancel();
    }
}
void RemoteSession::publishFrame(RfbWorker *worker, quint64 epoch) {
    if (m_worker != worker || epoch != m_epoch) return;
    auto frame = worker->takeFrame();
    if (m_state == State::Connected && !frame.isNull()) Q_EMIT frameChanged(frame);
}
void RemoteSession::pointer(const QPoint &position, int buttons) {
    if (m_worker && m_state == State::Connected)
        m_worker->enqueue({RfbWorker::Input::Pointer, position, 0, buttons});
}
void RemoteSession::key(quint32 symbol, bool down) {
    if (m_worker && m_state == State::Connected)
        m_worker->enqueue({RfbWorker::Input::Key, {}, symbol, 0, down});
}
void RemoteSession::releaseInput() {
    if (m_worker && m_state == State::Connected) m_worker->enqueue({RfbWorker::Input::Release});
}
bool RemoteSession::sendClipboard(const QString &text) {
    if (!m_worker || m_state != State::Connected || !m_shareClipboard || text.size() > 256 * 1024) return false;
    RfbWorker::Input input{RfbWorker::Input::Clipboard};
    input.text = text.toUtf8();
    return m_worker->enqueue(std::move(input));
}
