// SPDX-License-Identifier: GPL-3.0-or-later
// Own file source and receiver exercise the real panel during a Wayland drag.
#include "taskbar.h"
#include "buttons.h"
#include "launcherbadges.h"
#include "networkstatus.h"
#include "profilecontrol.h"
#include "notify/notificationserver.h"
#include "quick/systemcontrols.h"
#include "start/appindex.h"
#include "toplevels.h"
#include "tray/trayhost.h"
#include <QApplication>
#include <QDir>
#include <QDrag>
#include <QDragEnterEvent>
#include <QDropEvent>
#include <QFile>
#include <QMimeData>
#include <QMouseEvent>
#include <QProcess>
#include <QScreen>
#include <QtTest>

namespace {
const QString TargetId = QStringLiteral("org.example.KaryoDropTarget");
const QString SourceId = QStringLiteral("org.example.KaryoDropSource");
const QByteArray Payload("taskbar-native-file-drag-fixture\n");
QString root;
void write(const QString &name, const QByteArray &bytes)
{
    QFile file(root + QLatin1Char('/') + name);
    if (!file.open(QIODevice::WriteOnly) || file.write(bytes) != bytes.size())
        qFatal("Cannot write own drag fixture");
}
QByteArray read(const QString &name)
{
    QFile file(root + QLatin1Char('/') + name);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
}

class FileWindow : public QWidget
{
public:
    explicit FileWindow(bool source, Qt::DropAction action = Qt::CopyAction) : m_source(source), m_action(action)
    {
        setAcceptDrops(!source);
        setWindowTitle(source ? QStringLiteral("File source") : QStringLiteral("File receiver"));
    }
protected:
    void mousePressEvent(QMouseEvent *event) override { m_press = event->position().toPoint(); }
    void mouseMoveEvent(QMouseEvent *event) override
    {
        if (!m_source || !(event->buttons() & Qt::LeftButton) || m_dragging
            || (event->position().toPoint() - m_press).manhattanLength() < QApplication::startDragDistance())
            return;
        m_dragging = true;
        auto *mime = new QMimeData;
        mime->setUrls({QUrl::fromLocalFile(root + QStringLiteral("/payload.txt"))});
        QDrag drag(this);
        drag.setMimeData(mime);
        write(QStringLiteral("drag-started"), "started");
        const auto result = drag.exec(m_action);
        write(QStringLiteral("drag-finished"), QByteArray::number(int(result)));
    }
    void dragEnterEvent(QDragEnterEvent *event) override
    {
        if (!m_source && event->mimeData()->hasUrls()) event->acceptProposedAction();
    }
    void dropEvent(QDropEvent *event) override
    {
        const auto urls = event->mimeData()->urls();
        if (!m_source && urls.size() == 1
            && urls.first() == QUrl::fromLocalFile(root + QStringLiteral("/payload.txt"))
            && read(QStringLiteral("payload.txt")) == Payload) {
            event->acceptProposedAction();
            write(QStringLiteral("received"), Payload);
        }
    }
private:
    bool m_source, m_dragging = false;
    Qt::DropAction m_action;
    QPoint m_press;
};
}

class TaskbarFileDragTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void revealsMinimizedReceiverAndPreservesNativeDrag()
    {
        ToplevelManager toplevels;
        TrayHost tray;
        NetworkStatus network;
        AppIndex apps;
        LauncherBadges badges;
        NotificationServer notifications;
        NightLight nightLight;
        ProfileControl profiles;
        Taskbar bar(qGuiApp->primaryScreen(), &toplevels, &tray, &network, &apps,
                    &notifications, &nightLight, &profiles, &badges);
        bar.show();
        write(QStringLiteral("payload.txt"), Payload);
        QProcess target;
        target.setProcessChannelMode(QProcess::ForwardedChannels);
        target.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--target"), root});
        QVERIFY(target.waitForStarted());
        auto find = [&toplevels](const QString &id) -> Toplevel * {
            for (auto *window : toplevels.toplevels())
                if (window->appId() == id) return window;
            return nullptr;
        };
        QTRY_VERIFY_WITH_TIMEOUT(find(TargetId), 5000);
        QPointer<Toplevel> receiver = find(TargetId);
        receiver->minimizeWindow();
        QTRY_VERIFY_WITH_TIMEOUT(receiver->isMinimized(), 3000);

        QProcess source;
        source.setProcessChannelMode(QProcess::ForwardedChannels);
        source.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--source"), root});
        QVERIFY(source.waitForStarted());
        QTRY_VERIFY_WITH_TIMEOUT(find(SourceId) && find(SourceId)->isActive(), 5000);
        DockButton *button = nullptr;
        QTRY_VERIFY_WITH_TIMEOUT(([&] {
            for (auto *candidate : bar.findChildren<DockButton *>())
                if (candidate->accessibleName() == TargetId) button = candidate;
            return button;
        })(), 3000);

        QProcess pointer;
        pointer.start(QCoreApplication::applicationDirPath() + QStringLiteral("/karyo-taskbar-drag-pointer"));
        QVERIFY(pointer.waitForStarted());
        QVERIFY(pointer.canReadLine() || pointer.waitForReadyRead(3000));
        QCOMPARE(pointer.readLine().trimmed(), QByteArray("READY"));
        const auto screen = qGuiApp->primaryScreen()->geometry();
        auto command = [&pointer](const QByteArray &line) {
            if (pointer.write(line + '\n') != line.size() + 1) return false;
            if (pointer.bytesToWrite() && !pointer.waitForBytesWritten(1000)) return false;
            if (!pointer.canReadLine() && !pointer.waitForReadyRead(3000)) return false;
            const bool ok = pointer.readLine().trimmed() == "OK";
            QCoreApplication::processEvents();
            return ok;
        };
        auto move = [&](int x, int y) {
            return command(QByteArray("move ") + QByteArray::number(x) + ' ' + QByteArray::number(y)
                + ' ' + QByteArray::number(screen.width()) + ' ' + QByteArray::number(screen.height()));
        };
        QVERIFY(move(160, 160));
        QTest::qWait(100);
        QVERIFY(command("button 1"));
        QVERIFY(move(220, 180));
        QTRY_COMPARE_WITH_TIMEOUT(read(QStringLiteral("drag-started")), QByteArray("started"), 3000);
        const int x = button->geometry().center().x();
        const int y = screen.height() - bar.height() + button->geometry().center().y();
        qInfo() << "native drag hover point" << x << y;
        QVERIFY(move(x, y));
        QTest::qWait(180);
        QVERIFY(receiver->isMinimized());
        // Staying on the icon must not restart the dwell timer.
        QVERIFY(move(x + 2, y));
        // A compositor may retain the source's keyboard focus during DnD.
        // Visibility and actual delivery are the acceptance conditions.
        QTRY_VERIFY_WITH_TIMEOUT(receiver && !receiver->isMinimized(), 1600);
        QVERIFY(read(QStringLiteral("drag-finished")).isEmpty());
        QTest::qWait(700);
        QVERIFY(!receiver->isMinimized());
        QVERIFY(move(screen.width() * 3 / 4, screen.height() / 3));
        QTest::qWait(120);
        QVERIFY(command("button 0"));
        QTRY_COMPARE_WITH_TIMEOUT(read(QStringLiteral("received")), Payload, 3000);
        QTRY_COMPARE_WITH_TIMEOUT(read(QStringLiteral("drag-finished")), QByteArray::number(int(Qt::CopyAction)), 3000);
        QCOMPARE(read(QStringLiteral("payload.txt")), Payload);
        // A move released on the panel itself must not claim delivery and
        // cause an ordinary file manager to delete the original file.
        source.terminate();
        QVERIFY(source.waitForFinished(3000));
        QTRY_VERIFY_WITH_TIMEOUT(!find(SourceId), 3000);
        for (const auto &name : {"drag-started", "drag-finished", "received"})
            QFile::remove(root + QLatin1Char('/') + QString::fromLatin1(name));
        receiver->minimizeWindow();
        QTRY_VERIFY_WITH_TIMEOUT(receiver->isMinimized(), 3000);
        source.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--source-move"), root});
        QVERIFY(source.waitForStarted());
        QTRY_VERIFY_WITH_TIMEOUT(find(SourceId) && find(SourceId)->isActive(), 5000);
        QVERIFY(move(160, 160));
        QTest::qWait(100);
        QVERIFY(command("button 1"));
        QVERIFY(move(220, 180));
        QTRY_COMPARE_WITH_TIMEOUT(read(QStringLiteral("drag-started")), QByteArray("started"), 3000);
        QVERIFY(move(x, y));
        QTRY_VERIFY_WITH_TIMEOUT(!receiver->isMinimized(), 1600);
        QVERIFY(command("button 0"));
        QTRY_COMPARE_WITH_TIMEOUT(read(QStringLiteral("drag-finished")), QByteArray::number(int(Qt::IgnoreAction)), 3000);
        QVERIFY(read(QStringLiteral("received")).isEmpty());
        QCOMPARE(read(QStringLiteral("payload.txt")), Payload);
        pointer.write("quit\n");
        QVERIFY(pointer.waitForFinished(3000));
        source.terminate(); target.terminate();
        QVERIFY(source.waitForFinished(3000));
        QVERIFY(target.waitForFinished(3000));
    }
};

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    if (argc == 3 && (QByteArray(argv[1]) == "--target" || QByteArray(argv[1]) == "--source" || QByteArray(argv[1]) == "--source-move")) {
        const bool source = QByteArray(argv[1]) != "--target";
        root = QString::fromLocal8Bit(argv[2]);
        app.setDesktopFileName(source ? SourceId : TargetId);
        FileWindow window(source, QByteArray(argv[1]) == "--source-move" ? Qt::MoveAction : Qt::CopyAction);
        window.showMaximized();
        return app.exec();
    }
    const auto evidence = qEnvironmentVariable("KARYO_TEST_EVIDENCE");
    if (evidence.isEmpty()) return 2;
    root = evidence + QStringLiteral("/file-drag");
    if (!QDir().mkpath(root)) return 2;
    TaskbarFileDragTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "taskbarfiledragtest.moc"
