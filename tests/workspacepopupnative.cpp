// SPDX-License-Identifier: GPL-3.0-or-later
#include "workspacemenu.h"
#include "layersurface.h"
#include <karyo/ui/menu.h>
#include <QApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QImage>
#include <QProcess>
#include <QScreen>
#include <QWindow>
#include <QtTest>

static QJsonArray rect(QRect r) { return {r.x(), r.y(), r.width(), r.height()}; }
int main(int argc, char **argv)
{
    if (argc < 2 || qEnvironmentVariable("WLR_BACKENDS") != QLatin1String("headless")) return 77;
    QApplication app(argc, argv);
    QWidget panel(nullptr, Qt::FramelessWindowHint);
    panel.setWindowTitle("popup-fixture-panel");
    auto *screen = app.primaryScreen();
    LayerSurface::configure(&panel, screen, LayerSurface::LayerTop,
        LayerSurface::AnchorLeft | LayerSurface::AnchorRight | LayerSurface::AnchorBottom, 48);
    panel.resize(screen->size().width(), 48);
    panel.show();
    if (!QTest::qWaitForWindowExposed(&panel)) return 1;
    QProcess::execute("wlrctl", {"pointer", "move", "10000", "10000"});
    QTest::qWait(100);
    QProcess::execute("wlrctl", {"pointer", "click", "left"});
    QTest::qWait(100);
    WorkspaceMenu menu(&panel);
    menu.setWindowTitle("popup-fixture-workspaces");
    Karyo::Ui::styleMenu(&menu);
    auto *home = menu.addAction("Home"); home->setData(QJsonObject{{"user", "first"}});
    auto *work = menu.addAction("Work"); work->setData(QJsonObject{{"user", "second"}});
    auto *selected = argc > 2 && QByteArray(argv[2]) == "work" ? work : home;
    menu.addSeparator();
    menu.addAction("Add workspace…");
    QSignalSpy switches(selected, &QAction::triggered);
    QSignalSpy renames(&menu, &WorkspaceMenu::renameRequested);
    menu.popup(panel.mapToGlobal(QPoint(500, -menu.sizeHint().height() - 6)));
    QTest::qWait(300);
    menu.move(panel.mapToGlobal(QPoint(500, -menu.sizeHint().height() - 6)));
    QTest::qWait(300);
    const QPoint click(500 + menu.actionGeometry(selected).center().x(),
        screen->size().height() - 48 - menu.height() - 6 + menu.actionGeometry(selected).center().y());
    QProcess::execute("wlrctl", {"pointer", "move", "-10000", "-10000"});
    QProcess::execute("wlrctl", {"pointer", "move", QString::number(click.x()), QString::number(click.y())});
    QTest::qWait(100);
    if (argc > 3 && QByteArray(argv[3]) == "primary") {
        if (QProcess::execute("wlrctl", {"pointer", "click", "left"}) != 0) return 8;
        QTest::qWait(250);
        return !menu.isVisible() && switches.count() == 1 && renames.isEmpty() ? 0 : 9;
    }
    if (QProcess::execute("wlrctl", {"pointer", "click", "right"}) != 0) return 10;
    QTest::qWait(300);
    auto *nested = qobject_cast<QMenu *>(QApplication::activePopupWidget());
    if (!nested || nested == &menu) return 2;
    QJsonObject observation{{"panel",rect(panel.geometry())},{"menu",rect(menu.geometry())},
        {"row",rect(menu.actionGeometry(selected))},{"rename",rect(nested->geometry())},
        {"nestedRow",rect(nested->actionGeometry(nested->actions().first()))},
        {"parent",nested->windowHandle()->transientParent()->title()}};
    std::puts(QJsonDocument(observation).toJson(QJsonDocument::Compact).constData());
    if (QProcess::execute("grim", {QString::fromLocal8Bit(argv[1])}) != 0) return 5;
    const QImage frame(QString::fromLocal8Bit(argv[1]));
    const QPoint parentPixel(518, screen->size().height() - 48 - menu.height() - 6 + 18);
    if (!menu.isVisible() || frame.pixelColor(parentPixel).lightness() < 20) return 4;
    if (nested->mapToGlobal(nested->actionGeometry(nested->actions().first()).topLeft()).y()
        != menu.mapToGlobal(menu.actionGeometry(selected).topLeft()).y()) return 3;
    if (!switches.isEmpty() || !renames.isEmpty()) return 6;
    QTest::keyClick(nested, Qt::Key_Return);
    QTest::qWait(100);
    return !menu.isVisible() && switches.isEmpty() && renames.count() == 1
        && renames.first().first().toJsonObject() == selected->data().toJsonObject() ? 0 : 7;
}
