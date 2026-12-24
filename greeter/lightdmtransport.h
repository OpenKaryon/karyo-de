// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "transport.h"

struct _LightDMGreeter;
class LightdmTransport final : public GreeterTransport
{
public:
    LightdmTransport();
    ~LightdmTransport() override;
    bool connectToDaemon();
    bool isConnected() const override { return m_connected; }
    bool hideUsers() const;
    void createSession(const QString &user) override;
    void answer(const QString &response) override;
    void acknowledge() override {} // LightDM does not expect replies to notices.
    void startSession(const QStringList &session, const QStringList &) override;
    void cancelSession() override;

private:
    void complete();
    void check(bool ok);
    _LightDMGreeter *m_daemon;
    QString m_user;
    bool m_connected = false;
    bool m_cancelling = false;
};
