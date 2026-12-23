// SPDX-License-Identifier: GPL-3.0-or-later
#include "desktopicons.h"

#include <QApplication>
#include <QClipboard>
#include <QMessageBox>
#include <QMimeData>
#include <QTemporaryDir>
#include <QtTest>

#include <memory>

class DesktopIconsTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void liveBootOnly()
    {
        const QFileInfo image(QCoreApplication::applicationFilePath());
        QVERIFY(DesktopIcons::liveDirectory("boot=live", {}).isEmpty());
        QVERIFY(DesktopIcons::liveDirectory("quiet boot=live-old", image).isEmpty());
        QVERIFY(DesktopIcons::liveDirectory("xboot=live", image).isEmpty());
        QCOMPARE(DesktopIcons::liveDirectory("quiet  boot=live splash", image),
                 QStringLiteral("/usr/share/karyo/live-desktop"));
    }

    void readOnlyLauncher()
    {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto write = [&dir](QString name, QByteArray extra) {
            QFile file(dir.filePath(name + ".desktop"));
            QVERIFY(file.open(QIODevice::WriteOnly));
            QVERIFY(file.write("[Desktop Entry]\nType=Application\nName=Demo\nExec=true\n" + extra) > 0);
        };
        write("demo", "TryExec=true\n");
        write("missing", "TryExec=no-such-command-in-the-test\n");
        write("hidden", "NoDisplay=true\n");
        QVERIFY(QFile::link(dir.filePath("demo.desktop"), dir.filePath("link.desktop")));
        DesktopIcons view(nullptr);
        view.resize(640, 480);
        view.m_liveDir.clear();
        view.reload();
        QVERIFY(view.m_items.isEmpty());
        const auto path = dir.filePath("demo.desktop");
        const auto local = QDir(view.m_dir).filePath("demo.desktop");
        QVERIFY(QFile::copy(path, local));
        view.m_liveDir = dir.path();
        view.reload();
        QCOMPARE(view.m_items.size(), 2);
        QVERIFY(view.m_items.first().launcher && view.m_items.first().live);
        QCOMPARE(view.m_items.first().label, QStringLiteral("Demo"));
        QVERIFY(!view.m_items.last().launcher && !view.m_items.last().live);
        view.setSelection({path, local});
        QCOMPARE(view.selectedPaths(true), QStringList{local});
        view.setSelection({path});
        QTest::keyClick(&view, Qt::Key_F2);
        QVERIFY(!view.m_editor);
        QApplication::clipboard()->setText("unchanged");
        view.copySelection(true);
        QCOMPARE(QApplication::clipboard()->text(), QStringLiteral("unchanged"));
        QMimeData mime;
        mime.setUrls({QUrl::fromLocalFile(local)});
        int target = -1;
        QVERIFY(!view.dropTarget(view.cellRect(0).center(), &mime, false, &target));
        view.trashSelection();
        QVERIFY(QFileInfo::exists(path));
        QVERIFY(QFileInfo::exists(local));
        QVERIFY(QFile::remove(local));
    }

    void copyFailureOutlivesTheView()
    {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const QString missing = dir.filePath("missing.txt");
        auto view = std::make_unique<DesktopIcons>(nullptr);
        view->copyOrMove({missing}, dir.path(), false);
        view.reset(); // As when the primary output is replaced.
        const auto message = []() -> QMessageBox * {
            for (auto *widget : QApplication::topLevelWidgets()) {
                if (auto *box = qobject_cast<QMessageBox *>(widget))
                    return box;
            }
            return nullptr;
        };
        QTRY_VERIFY(message());
        QVERIFY(message()->text().contains(missing));
        message()->close();
    }

};

int main(int argc, char **argv)
{
    QTemporaryDir home;
    if (!home.isValid())
        return 2;
    qputenv("HOME", home.path().toUtf8());
    qputenv("XDG_CONFIG_HOME", home.filePath("config").toUtf8());
    QApplication app(argc, argv);
    DesktopIconsTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "desktopiconstest.moc"
