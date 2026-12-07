// SPDX-License-Identifier: GPL-3.0-or-later
#include <karyo/ui/style.h>
#include <karyo/ui/theme.h>
#include <karyo/ui/window.h>
#include <karyo/ui/icons.h>
#include <QDialog>
#include <QLineEdit>
#include <QMenu>
#include <QPushButton>
#include <QSlider>
#include <QStyleFactory>
#include <QStyleOptionSlider>
#include <QVBoxLayout>
#include <QtTest>

class StyleTest : public QObject
{
    Q_OBJECT
private slots:
    void initTestCase()
    {
        QVERIFY(QStyleFactory::keys().contains(QStringLiteral("Karyo"), Qt::CaseInsensitive));
        QVERIFY(QApplication::setStyle(QStringLiteral("Karyo")));
    }

    void factoryAndPalette()
    {
        QCOMPARE(qApp->style()->objectName().toLower(), QStringLiteral("karyo"));
        QCOMPARE(qApp->palette().color(QPalette::Window), Karyo::Ui::Theme::current().win);
    }

    void fileNavigationIconsFollowThemeAndScale()
    {
        Karyo::Ui::KaryoStyle style;
        for (auto standard : {QStyle::SP_DirIcon, QStyle::SP_DirHomeIcon,
                              QStyle::SP_FileDialogToParent, QStyle::SP_FileDialogNewFolder,
                              QStyle::SP_FileDialogBack, QStyle::SP_FileDialogListView,
                              QStyle::SP_FileDialogDetailedView}) {
            const QIcon icon = style.standardIcon(standard);
            QVERIFY(icon.name().startsWith(QStringLiteral("karyo:")));
            QVERIFY(!icon.pixmap(24).isNull());
        }
        const QIcon retained = style.standardIcon(QStyle::SP_DirIcon);
        Karyo::Ui::Theme::setScheme(Karyo::Ui::ColorScheme::Light);
        const QImage light = retained.pixmap(24).toImage();
        Karyo::Ui::Theme::setScheme(Karyo::Ui::ColorScheme::Dark);
        QVERIFY(retained.pixmap(24).toImage() != light);
        const QPixmap scaled = retained.pixmap(QSize(24, 24), 2);
        QCOMPARE(scaled.size(), QSize(48, 48));
        QCOMPARE(scaled.devicePixelRatio(), qreal(2));
        QVERIFY(!style.standardPixmap(QStyle::SP_MessageBoxInformation).isNull());
        Karyo::Ui::Theme::setScheme(Karyo::Ui::ColorScheme::Light);
    }

    void sliderHandleFitsItsBounds()
    {
        QSlider slider(Qt::Horizontal);
        QStyleOptionSlider option;
        option.initFrom(&slider);
        option.rect = QRect(0, 0, 180, 32);
        option.orientation = Qt::Horizontal;
        option.minimum = 0;
        option.maximum = 100;
        option.sliderPosition = 50;
        const QRect handle = slider.style()->subControlRect(
            QStyle::CC_Slider, &option, QStyle::SC_SliderHandle, &slider);
        QVERIFY(handle.isValid());
        QVERIFY(option.rect.contains(handle));
    }

    void clientFrameIsExplicitAndSkipsOwnWindows()
    {
        QDialog dialog;
        dialog.resize(320, 200);
        dialog.show();
        QCoreApplication::processEvents();
        const bool enabled = qEnvironmentVariableIntValue("KARYO_CLIENT_FRAME") > 0;
        QCOMPARE(dialog.property("_karyo_client_frame").toInt() == 2, enabled);
        Karyo::Ui::KaryoWindow own;
        own.show();
        QCoreApplication::processEvents();
        QVERIFY(!own.property("_karyo_client_frame").isValid());
        QMenu menu;
        QVERIFY(!menu.property("_karyo_client_frame").isValid());
    }

    void standardControlsRender()
    {
        for (auto scheme : {Karyo::Ui::ColorScheme::Light, Karyo::Ui::ColorScheme::Dark}) {
            Karyo::Ui::Theme::setScheme(scheme);
            QWidget content;
            auto *layout = new QVBoxLayout(&content);
            layout->addWidget(new QPushButton(QStringLiteral("Connect")));
            layout->addWidget(new QLineEdit(QStringLiteral("Example")));
            layout->addWidget(new QSlider(Qt::Horizontal));
            content.resize(320, 200);
            content.show();
            QCoreApplication::processEvents();
            QVERIFY(!content.grab().isNull());
        }
    }
};
QTEST_MAIN(StyleTest)
#include "styletest.moc"
