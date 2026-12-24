// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QJsonObject>
#include <QObject>
#include <QStringList>

// The window and prompt state machine are shared by both display managers.
// Only the transport talks to a daemon. The UI never calls PAM directly.
class GreeterTransport : public QObject
{
    Q_OBJECT
public:
    using QObject::QObject;
    virtual bool isConnected() const = 0;
    virtual void createSession(const QString &user) = 0;
    virtual void answer(const QString &response) = 0;
    virtual void acknowledge() = 0;
    virtual void startSession(const QStringList &command, const QStringList &environment) = 0;
    virtual void cancelSession() = 0;

Q_SIGNALS:
    void response(const QJsonObject &message);
    void disconnected();
    void failed(const QString &message);
};
