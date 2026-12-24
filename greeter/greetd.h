// SPDX-License-Identifier: GPL-3.0-or-later
// The greetd IPC (greetd-ipc(7)): JSON messages with a native-endian
// 32-bit length over the socket in $GREETD_SOCK.
#pragma once

#include "transport.h"

class QLocalSocket;

class Greetd : public GreeterTransport
{
    Q_OBJECT
public:
    explicit Greetd(QObject *parent = nullptr);

    bool connectToDaemon();
    bool isConnected() const override;
    void createSession(const QString &user) override;
    void answer(const QString &response) override;
    // Acknowledges an info or error message without a response.
    void acknowledge() override;
    void startSession(const QStringList &command, const QStringList &environment) override;
    void cancelSession() override;

private:
    void send(const QJsonObject &message);
    void read();
    void fail(const QString &message);

    QLocalSocket *m_socket;
    QByteArray m_buffer;
    bool m_failed = false;
};
