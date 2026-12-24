// SPDX-License-Identifier: GPL-3.0-or-later
#include <lightdm.h>
#include "lightdmtransport.h"
#include <QCoreApplication>
#include <QRegularExpression>

LightdmTransport::LightdmTransport()
    : m_daemon(lightdm_greeter_new())
{
    g_signal_connect(m_daemon, "show-prompt",
        G_CALLBACK(+[](LightDMGreeter *, const char *text, LightDMPromptType type, gpointer data) {
            auto *self = static_cast<LightdmTransport *>(data);
            if (!self->m_cancelling)
                Q_EMIT self->response({{"type", "auth_message"}, {"auth_message", QString::fromUtf8(text)},
                    {"auth_message_type", type == LIGHTDM_PROMPT_TYPE_SECRET ? "secret" : "visible"}});
        }), this);
    g_signal_connect(m_daemon, "show-message",
        G_CALLBACK(+[](LightDMGreeter *, const char *text, LightDMMessageType type, gpointer data) {
            auto *self = static_cast<LightdmTransport *>(data);
            if (!self->m_cancelling)
                Q_EMIT self->response({{"type", "auth_message"}, {"auth_message", QString::fromUtf8(text)},
                    {"auth_message_type", type == LIGHTDM_MESSAGE_TYPE_ERROR ? "error" : "info"}});
        }), this);
    g_signal_connect(m_daemon, "authentication-complete",
        G_CALLBACK(+[](LightDMGreeter *, gpointer data) {
            static_cast<LightdmTransport *>(data)->complete();
        }), this);
}

LightdmTransport::~LightdmTransport()
{
    g_signal_handlers_disconnect_by_data(m_daemon, this);
    g_object_unref(m_daemon);
}

bool LightdmTransport::connectToDaemon()
{
    m_connected = lightdm_greeter_connect_to_daemon_sync(m_daemon, nullptr);
    return m_connected;
}

bool LightdmTransport::hideUsers() const
{
    return lightdm_greeter_get_hide_users_hint(m_daemon);
}

void LightdmTransport::check(bool ok)
{
    if (!ok) {
        m_connected = false;
        Q_EMIT disconnected();
    }
}

void LightdmTransport::createSession(const QString &user)
{
    m_user = user;
    check(lightdm_greeter_authenticate(m_daemon, user.toUtf8().constData(), nullptr));
}

void LightdmTransport::answer(const QString &response)
{
    auto bytes = response.toUtf8();
    const bool ok = lightdm_greeter_respond(m_daemon, bytes.constData(), nullptr);
    bytes.fill(0);
    check(ok);
}

void LightdmTransport::complete()
{
    if (m_cancelling) {
        m_cancelling = false;
        Q_EMIT response({{"type", "success"}});
    } else if (lightdm_greeter_get_is_authenticated(m_daemon)
            && !m_user.isEmpty() && m_user == QString::fromUtf8(lightdm_greeter_get_authentication_user(m_daemon))) {
        Q_EMIT response({{"type", "success"}});
    } else {
        Q_EMIT response({{"type", "error"}, {"error_type", "auth_error"}});
    }
}

void LightdmTransport::cancelSession()
{
    m_user.clear();
    if (!lightdm_greeter_get_in_authentication(m_daemon)) {
        Q_EMIT response({{"type", "success"}});
        return;
    }
    m_cancelling = true;
    check(lightdm_greeter_cancel_authentication(m_daemon, nullptr));
}

void LightdmTransport::startSession(const QStringList &session, const QStringList &)
{
    static const QRegularExpression valid(QStringLiteral("\\A[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}\\z"));
    if (session.size() != 1 || !valid.match(session.first()).hasMatch() || m_user.isEmpty()
        || !lightdm_greeter_get_is_authenticated(m_daemon)
        || m_user != QString::fromUtf8(lightdm_greeter_get_authentication_user(m_daemon))) {
        check(false);
        return;
    }
    if (!lightdm_greeter_start_session_sync(m_daemon, session.first().toUtf8().constData(), nullptr)) {
        Q_EMIT response({{"type", "error"}, {"description", QCoreApplication::translate("LightdmTransport", "Could not start the session.")}});
        return;
    }
    Q_EMIT response({{"type", "success"}});
}
