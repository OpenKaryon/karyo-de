// SPDX-License-Identifier: GPL-3.0-or-later
#include "vncfixture.h"
#include <QMutexLocker>
#include <QTcpServer>
#include <rfb/rfb.h>
#include <arpa/inet.h>
#include <fcntl.h>
#include <sys/resource.h>

TestVncServer::TestVncServer() : m_frame(320, 200, QImage::Format_RGB32) {
    // Some SDKs inherit a billion-descriptor limit. Bound the test server's
    // descriptor range so it can accept the first connection before timeout.
    struct rlimit files {};
    if (::getrlimit(RLIMIT_NOFILE, &files) == 0 && files.rlim_cur > 65536) {
        files.rlim_cur = 65536;
        if (::setrlimit(RLIMIT_NOFILE, &files) != 0)
            qFatal("Cannot bound the test server descriptor limit");
    }
    QTcpServer reserve;
    if (reserve.listen(QHostAddress::LocalHost)) port = reserve.serverPort();
    m_frame.fill(color);
}
TestVncServer::~TestVncServer() {
    requestInterruption();
    wait();
}
QString TestVncServer::clipboard() const {
    QMutexLocker lock(&m_mutex);
    return m_clipboard;
}
void TestVncServer::offerClipboard(const QString &text) {
    QMutexLocker lock(&m_mutex);
    m_offer = text;
    m_offerPending = true;
}
void TestVncServer::run() {
    if (!port) return;
    auto *screen = rfbGetScreen(nullptr, nullptr, m_frame.width(), m_frame.height(), 8, 3, 4);
    if (!screen) return;
    screen->screenData = this;
    screen->frameBuffer = reinterpret_cast<char *>(m_frame.bits());
    screen->port = port;
    screen->ipv6port = -1;
    screen->listenInterface = htonl(INADDR_LOOPBACK);
    screen->desktopName = "Temporary remote display fixture";
    screen->alwaysShared = TRUE;
    screen->serverFormat.redShift = 16;
    screen->serverFormat.greenShift = 8;
    screen->serverFormat.blueShift = 0;
    char password[] = "vnc-test";
    char *passwords[] = {password, nullptr};
    screen->authPasswdData = passwords;
    screen->passwordCheck = rfbCheckPasswordByList;
    screen->newClientHook = [](rfbClientPtr client) {
        ::fcntl(client->sock, F_SETFD, FD_CLOEXEC);
        auto *self = static_cast<TestVncServer *>(client->screen->screenData);
        ++self->connections;
        client->clientGoneHook = [](rfbClientPtr client) {
            ++static_cast<TestVncServer *>(client->screen->screenData)->departures;
        };
        return RFB_CLIENT_ACCEPT;
    };
    screen->kbdAddEvent = [](rfbBool down, rfbKeySym, rfbClientPtr client) {
        auto *self = static_cast<TestVncServer *>(client->screen->screenData);
        if (down) ++self->keyDown;
        else ++self->keyUp;
    };
    screen->ptrAddEvent = [](int buttons, int x, int y, rfbClientPtr client) {
        auto *self = static_cast<TestVncServer *>(client->screen->screenData);
        self->pointerX = x;
        self->pointerY = y;
        if (buttons) ++self->pointerPress;
    };
    screen->setXCutText = [](char *text, int length, rfbClientPtr client) {
        auto *self = static_cast<TestVncServer *>(client->screen->screenData);
        QMutexLocker lock(&self->m_mutex);
        self->m_clipboard = QString::fromLatin1(text, length);
    };
    screen->setXCutTextUTF8 = [](char *text, int length, rfbClientPtr client) {
        auto *self = static_cast<TestVncServer *>(client->screen->screenData);
        QMutexLocker lock(&self->m_mutex);
        if (length && text[length - 1] == '\0') --length;
        self->m_clipboard = QString::fromUtf8(text, length);
    };
    rfbInitServer(screen);
    if (screen->listenSock != RFB_INVALID_SOCKET) ::fcntl(screen->listenSock, F_SETFD, FD_CLOEXEC);
    ready = screen->listenSock != RFB_INVALID_SOCKET;
    while (ready.load() && !isInterruptionRequested()) {
        if (m_disconnect.exchange(false)) {
            auto iterator = rfbGetClientIterator(screen);
            while (auto *client = rfbClientIteratorNext(iterator)) rfbCloseClient(client);
            rfbReleaseClientIterator(iterator);
        }
        {
            QMutexLocker lock(&m_mutex);
            if (m_offerPending) {
                auto utf8 = m_offer.toUtf8(), latin = m_offer.toLatin1();
                rfbSendServerCutTextUTF8(screen, utf8.data(), utf8.size(), latin.data(), latin.size());
                m_offerPending = false;
            }
        }
        rfbProcessEvents(screen, 10000);
    }
    rfbShutdownServer(screen, TRUE);
    rfbScreenCleanup(screen);
}
