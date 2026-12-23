// SPDX-License-Identifier: GPL-3.0-or-later
#include "processactions.h"
#include "processespage.h"
#include "performancepage.h"
#include "processmodel.h"
#include "tablepages.h"
#include <QAbstractButton>
#include <QDir>
#include <QElapsedTimer>
#include <QFile>
#include <QItemSelectionModel>
#include <QLabel>
#include <QProcess>
#include <QTemporaryDir>
#include <QSettings>
#include <QFileInfo>
#include <QTest>
#include <QTimer>
#include <QTreeView>
#include <csignal>
#include <sys/resource.h>

class PagesTest : public QObject
{
    Q_OBJECT
    QTemporaryDir m_root;
    QByteArray m_systemEntry;
    void write(const QString &path, const QByteArray &data)
    {
        QVERIFY(QDir().mkpath(QFileInfo(path).absolutePath()));
        QFile file(path);
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(data), data.size());
    }
    QByteArray read(const QString &path)
    {
        QFile file(path);
        if (!file.open(QIODevice::ReadOnly)) return {};
        return file.readAll();
    }
    QAbstractButton *button(QWidget &page, const QString &text)
    {
        for (auto *button : page.findChildren<QAbstractButton *>())
            if (button->text() == text) return button;
        return nullptr;
    }
private Q_SLOTS:
    void initTestCase()
    {
        QVERIFY(m_root.isValid());
        qputenv("XDG_CONFIG_HOME", m_root.filePath(QStringLiteral("user")).toUtf8());
        qputenv("XDG_CONFIG_DIRS", m_root.filePath(QStringLiteral("system")).toUtf8());
        m_systemEntry = "[Desktop Entry]\nType=Application\nName=Startup fixture\nExec=true\nX-GNOME-Autostart-enabled=false\nActions=Extra;\n\n[Desktop Action Extra]\nName=Extra\nExec=true\nHidden=true\n";
        write(m_root.filePath(QStringLiteral("system/autostart/fixture.desktop")), m_systemEntry);
    }
    void startupOverridePreservesSourceAndActions()
    {
        StartupPage page;
        auto *view = page.findChild<QTreeView *>();
        QVERIFY(view);
        QCOMPARE(view->model()->rowCount(), 1);
        view->setCurrentIndex(view->model()->index(0, 0));
        auto *enable = button(page, QStringLiteral("Enable"));
        auto *disable = button(page, QStringLiteral("Disable"));
        QVERIFY(enable && disable);
        enable->click();
        const QString target = m_root.filePath(QStringLiteral("user/autostart/fixture.desktop"));
        const QByteArray enabled = read(target);
        QVERIFY(enabled.contains("Hidden=false"));
        QVERIFY(enabled.contains("X-GNOME-Autostart-enabled=true"));
        QVERIFY(enabled.endsWith("[Desktop Action Extra]\nName=Extra\nExec=true\nHidden=true\n"));
        QCOMPARE(read(m_root.filePath(QStringLiteral("system/autostart/fixture.desktop"))), m_systemEntry);
        view->setCurrentIndex(view->model()->index(0, 0));
        disable->click();
        QSettings saved(target, QSettings::IniFormat);
        QVERIFY(saved.value(QStringLiteral("Desktop Entry/Hidden")).toBool());
        QCOMPARE(read(m_root.filePath(QStringLiteral("system/autostart/fixture.desktop"))), m_systemEntry);
    }
    void servicesStayResponsiveAndKeepUserScope()
    {
        const QString bin = m_root.filePath(QStringLiteral("bin"));
        const QString command = bin + QStringLiteral("/systemctl");
        const QString log = m_root.filePath(QStringLiteral("systemctl-args"));
        write(command, "#!/bin/sh\ncase \"$*\" in *list-units*) /bin/sleep 1; printf 'fixture.service loaded active running Fixture\\n';; *) printf '%s\\n' \"$*\" > \"$KARYO_QA_SYSTEMCTL_LOG\";; esac\n");
        QVERIFY(QFile::setPermissions(command, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        const QByteArray oldPath = qgetenv("PATH");
        qputenv("PATH", bin.toUtf8() + ":" + oldPath);
        qputenv("KARYO_QA_SYSTEMCTL_LOG", log.toUtf8());
        ServicesPage page;
        bool tick = false;
        QTimer::singleShot(10, &page, [&] { tick = true; });
        QElapsedTimer elapsed;
        elapsed.start();
        page.show();
        QTRY_VERIFY_WITH_TIMEOUT(tick, 300);
        QVERIFY(elapsed.elapsed() < 500);
        auto *view = page.findChild<QTreeView *>();
        QVERIFY(view);
        QTRY_COMPARE_WITH_TIMEOUT(view->model()->rowCount(), 2, 5000);
        for (int row = 0; row < 2; ++row) {
            if (view->model()->index(row, 1).data().toString() == QStringLiteral("User"))
                view->setCurrentIndex(view->model()->index(row, 0));
        }
        auto *start = button(page, QStringLiteral("Start"));
        QVERIFY(start);
        start->click();
        QTRY_VERIFY(QFile::exists(log));
        QCOMPARE(read(log).trimmed(), QByteArray("--user start -- fixture.service"));
        QTRY_VERIFY_WITH_TIMEOUT(page.findChildren<QProcess *>().isEmpty(), 5000);
        qputenv("PATH", oldPath);
    }
    void refreshKeepsSelectedProcesses()
    {
        const QString proc = m_root.filePath(QStringLiteral("selection/proc"));
        const auto process = [&](int pid, int ticks) {
            const QByteArray id = QByteArray::number(pid);
            QList<QByteArray> fields(22, QByteArray("0"));
            fields[0] = "S";
            fields[1] = "1";
            fields[11] = QByteArray::number(ticks);
            fields[19] = "7";
            write(proc + QStringLiteral("/%1/stat").arg(pid), id + " (fixture" + id + ") " + fields.join(' '));
            write(proc + QStringLiteral("/%1/cmdline").arg(pid), "fixture" + id);
        };
        for (int pid = 100; pid < 103; ++pid)
            process(pid, 0);
        qint64 now = 1000;
        Sampler sampler(proc, m_root.filePath(QStringLiteral("selection/sys")), [&] { return now; });
        sampler.setInterval(0);
        ProcessesPage page(&sampler);
        auto *view = page.findChild<QTreeView *>();
        QVERIFY(view);
        auto *model = qobject_cast<ProcessModel *>(view->model());
        QVERIFY(model);
        view->sortByColumn(ProcessModel::Cpu, Qt::DescendingOrder);
        const auto selected = [view] {
            QStringList keys;
            for (const QModelIndex &index : view->selectionModel()->selectedRows())
                keys.append(index.data(ProcessModel::KeyRole).toString());
            keys.sort();
            return keys;
        };
        const QString first = QStringLiteral("pid:100:7");
        const QString second = QStringLiteral("pid:102:7");
        const auto select = QItemSelectionModel::Select | QItemSelectionModel::Rows;
        view->selectionModel()->select(model->indexForKey(first), select);
        view->selectionModel()->setCurrentIndex(model->indexForKey(second), select);
        QCOMPARE(selected(), QStringList({first, second}));
        // Rows move: the last process becomes the busiest and a new one appears.
        now += 1000;
        process(102, 20);
        process(103, 0);
        sampler.refresh();
        QCOMPARE(model->indexForKey(second).row(), 0);
        QCOMPARE(selected(), QStringList({first, second}));
        QCOMPARE(view->currentIndex().data(ProcessModel::KeyRole).toString(), second);
        // A deselected current row stays deselected.
        view->selectionModel()->select(view->currentIndex(), QItemSelectionModel::Deselect | QItemSelectionModel::Rows);
        sampler.refresh();
        QCOMPARE(selected(), QStringList({first}));
        // An exited process does not pass its selection to another row.
        QVERIFY(QDir(proc + QStringLiteral("/100")).removeRecursively());
        sampler.refresh();
        QVERIFY(selected().isEmpty());
    }
    void refreshFollowsSelectedDevice()
    {
        const QString root = m_root.filePath(QStringLiteral("devices"));
        const QByteArray sda = "8 0 sda 1 0 10 0 1 0 10 0 0 10 0\n";
        write(root + QStringLiteral("/proc/diskstats"), sda);
        write(root + QStringLiteral("/proc/net/dev"), "header\nheader\neth0: 1 0 0 0 0 0 0 0 1 0\n");
        QVERIFY(QDir().mkpath(root + QStringLiteral("/sys/class/net/eth0/device")));
        qint64 now = 1000;
        Sampler sampler(root + QStringLiteral("/proc"), root + QStringLiteral("/sys"), [&] { return now; });
        sampler.setInterval(0);
        PerformancePage page(&sampler);
        page.resize(1000, 700);
        page.show();
        QWidget *devices = nullptr;
        for (auto *widget : page.findChildren<QWidget *>()) {
            if (widget->inherits("DeviceList"))
                devices = widget;
        }
        QVERIFY(devices);
        const auto shows = [&page](const QString &text) {
            for (const auto *label : page.findChildren<QLabel *>()) {
                if (label->text() == text)
                    return true;
            }
            return false;
        };
        // Rows: CPU, memory, sda, eth0.
        const int rowHeight = devices->minimumHeight() / 4;
        QTest::mouseClick(devices, Qt::LeftButton, {}, QPoint(20, 3 * rowHeight + 10));
        QVERIFY(shows(QStringLiteral("eth0")));
        // A new disk is listed before the network interfaces.
        now += 1000;
        write(root + QStringLiteral("/proc/diskstats"), sda + "8 16 sdb 1 0 10 0 1 0 10 0 0 10 0\n");
        sampler.refresh();
        QCOMPARE(sampler.disks().size(), 2);
        QVERIFY(shows(QStringLiteral("eth0")));
        QVERIFY(!shows(QStringLiteral("sdb")));
    }
    void controlsOnlyTheSampledChild()
    {
        ProcessInfo invalid;
        QString invalidError;
        QVERIFY(!ProcessActions::signal(invalid, SIGTERM, &invalidError));
        invalid.pid = -1;
        QVERIFY(!ProcessActions::signal(invalid, SIGTERM, &invalidError));
        QProcess child;
        child.start(QStringLiteral("/bin/sleep"), {QStringLiteral("30")});
        QVERIFY(child.waitForStarted());
        Sampler sampler;
        sampler.setInterval(0);
        const auto process = sampler.processes().value(pid_t(child.processId()));
        QVERIFY(process.pid > 1);
        auto stale = process;
        ++stale.startTicks;
        QString error;
        QVERIFY(!ProcessActions::signal(stale, SIGTERM, &error));
        QVERIFY(!error.isEmpty());
        QVERIFY(!child.waitForFinished(50));
        QVERIFY(ProcessActions::efficiency(process, &error));
        QCOMPARE(getpriority(PRIO_PROCESS, id_t(process.pid)), 19);
        QVERIFY(ProcessActions::signal(process, SIGTERM, &error));
        QVERIFY(child.waitForFinished(3000));
        QVERIFY(!ProcessActions::signal(process, SIGTERM, &error));
        ProcessesPage processes(&sampler);
        PerformancePage performance(&sampler);
        QVERIFY(processes.findChild<QTreeView *>());
    }
};
QTEST_MAIN(PagesTest)
#include "pagestest.moc"
