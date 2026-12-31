// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QImage>
#include <QObject>
#include <QPoint>
#include <QString>

class RfbWorker;

struct RemoteOptions {
    QString host;
    quint16 port = 5900;
    QString username;
    QString password;
    bool viewOnly = false;
    bool shareClipboard = false;
    QString localDisplay;
};

// One RFB connection, independent of the window's display mode and desktop.
class RemoteSession : public QObject {
    Q_OBJECT
public:
    enum class State { Idle, Resolving, Connecting, Connected, Stopping, Error };
    Q_ENUM(State)
    explicit RemoteSession(QObject *parent = nullptr);
    ~RemoteSession() override;
    bool start(const RemoteOptions &options);
    void stop();
    State state() const { return m_state; }
    bool active() const { return m_lookup >= 0 || m_worker; }
    QString message() const { return m_message; }
    void pointer(const QPoint &position, int buttons);
    void key(quint32 symbol, bool down);
    void releaseInput();
    // Returns false when the text was dropped; it is never kept for a later connection.
    bool sendClipboard(const QString &text);
Q_SIGNALS:
    void stateChanged();
    void frameChanged(const QImage &frame);
    void clipboardReceived(const QString &text);
    void stopped();
private:
    void launchWorker(const RemoteOptions &, const QString &, quint64);
    friend class RfbWorker;
    void setState(State state, const QString &message);
    void publishFrame(RfbWorker *worker, quint64 epoch);
    RfbWorker *m_worker = nullptr;
    State m_state = State::Idle;
    QString m_message;
    int m_lookup = -1;
    quint64 m_epoch = 0;
    bool m_shareClipboard = false;
};
