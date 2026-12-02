// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QImage>
#include <QMutex>
#include <QThread>
#include <atomic>

class TestVncServer : public QThread {
public:
    TestVncServer();
    ~TestVncServer() override;
    QString clipboard() const;
    void offerClipboard(const QString &text);
    void disconnectClients() { m_disconnect = true; }
    quint16 port = 0;
    std::atomic<bool> ready{false};
    std::atomic<int> connections{0}, departures{0}, keyDown{0}, keyUp{0};
    std::atomic<int> pointerX{0}, pointerY{0}, pointerPress{0};
    const QColor color{20, 105, 191};
private:
    void run() override;
    QImage m_frame;
    mutable QMutex m_mutex;
    QString m_clipboard;
    QString m_offer;
    bool m_offerPending = false;
    std::atomic<bool> m_disconnect{false};
};
