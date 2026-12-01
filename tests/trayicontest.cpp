// SPDX-License-Identifier: GPL-3.0-or-later
#include "tray/trayhost.h"
#include "tray/trayitem.h"
#include "trayflyout.h"
#include <karyo/ui/style.h>
#include <karyo/ui/theme.h>
#include <QDBusArgument>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusMetaType>
#include <QDBusPendingCall>
#include <QDateTime>
#include <QFile>
#include <QFileInfo>
#include <QImage>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QtEndian>
#include <QtTest>
#include <QLabel>
#include <QPainter>
#include <QColorSpace>
#include <QHBoxLayout>
#include <QVBoxLayout>
#include <QProcess>
#include <QScreen>
#include <QTextStream>
#include <QTimer>
#include <functional>

struct WireImage { int width=0, height=0; QByteArray bytes; };
using WireImages=QList<WireImage>;
Q_DECLARE_METATYPE(WireImage)
Q_DECLARE_METATYPE(WireImages)
QDBusArgument &operator<<(QDBusArgument &arg,const WireImage &image) {
    arg.beginStructure();arg << image.width << image.height << image.bytes;arg.endStructure();return arg;
}
const QDBusArgument &operator>>(const QDBusArgument &arg,WireImage &image) {
    arg.beginStructure();arg >> image.width >> image.height >> image.bytes;arg.endStructure();return arg;
}
WireImages wire(const QImage &image) {
    if (image.isNull()) return {};
    WireImage result{image.width(),image.height(),QByteArray(image.width()*image.height()*4,Qt::Uninitialized)};
    for (int y=0;y<image.height();++y)
        for (int x=0;x<image.width();++x)
            qToBigEndian<quint32>(image.pixel(x,y),reinterpret_cast<uchar *>(result.bytes.data())+(y*image.width()+x)*4);
    return {result};
}
QImage solid(QColor color) { QImage image(32,32,QImage::Format_ARGB32);image.fill(color);return image; }

class ImageItem : public QObject {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface","org.kde.StatusNotifierItem")
    Q_PROPERTY(QString Id READ id)
    Q_PROPERTY(QString Title READ title)
    Q_PROPERTY(QString Status READ status)
    Q_PROPERTY(QString IconName READ iconName)
    Q_PROPERTY(QString IconThemePath READ themePath)
    Q_PROPERTY(WireImages IconPixmap READ iconPixmap)
    Q_PROPERTY(QString AttentionIconName READ attentionName)
    Q_PROPERTY(WireImages AttentionIconPixmap READ attentionPixmap)
    Q_PROPERTY(QString OverlayIconName READ overlayName)
    Q_PROPERTY(WireImages OverlayIconPixmap READ overlayPixmap)
public:
    QString named,theme,attentionNamed,overlayNamed,state=QStringLiteral("Active");
    QImage normal=solid(Qt::blue),attention=solid(Qt::yellow),overlay,normalSmall;
    QString id() const { return QStringLiteral("org.example.TrayImages"); }
    QString title() const { return QStringLiteral("Tray image fixture"); }
    QString status() const { return state; }
    QString iconName() const { return named; }
    QString themePath() const { return theme; }
    QString attentionName() const { return attentionNamed; }
    QString overlayName() const { return overlayNamed; }
    WireImages iconPixmap() const { return wire(normalSmall)+wire(normal); }
    WireImages attentionPixmap() const { return wire(attention); }
    WireImages overlayPixmap() const { return wire(overlay); }
Q_SIGNALS:
    void NewIcon();
    void NewAttentionIcon();
    void NewOverlayIcon();
    void NewStatus(const QString &status);
};

struct ImageFixture {
    TrayHost host;
    ImageItem source;
    QDBusConnection producer=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"tray-image-producer");
    ImageFixture() {
        producer.registerService("org.example.TrayImages");
        producer.registerObject("/StatusNotifierItem",&source,QDBusConnection::ExportAllProperties|QDBusConnection::ExportAllSignals);
        auto call=QDBusMessage::createMethodCall("org.kde.StatusNotifierWatcher","/StatusNotifierWatcher",
            "org.kde.StatusNotifierWatcher","RegisterStatusNotifierItem");
        call << QStringLiteral("org.example.TrayImages");producer.asyncCall(call);
    }
    ~ImageFixture() {
        producer.unregisterObject("/StatusNotifierItem");producer.unregisterService("org.example.TrayImages");
        QDBusConnection::disconnectFromBus("tray-image-producer");
    }
    TrayItem *item() const { return host.visibleItems().value(0); }
};
QColor pixel(TrayItem *item,int x=8,int y=8) {
    return item->icon().pixmap(QSize(32,32)).toImage().pixelColor(x,y);
}

class TrayIconsTest : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void initTestCase() {
        qDBusRegisterMetaType<WireImage>();qDBusRegisterMetaType<WireImages>();
    }
    void fullIconReplacementAndAttention() {
        ImageFixture fixture;
        QTRY_VERIFY(fixture.item() && !fixture.item()->icon().isNull());
        QCOMPARE(pixel(fixture.item()),QColor(Qt::blue));
        for (auto color:{Qt::green,Qt::red,Qt::blue}) {
            fixture.source.normal=solid(color);Q_EMIT fixture.source.NewIcon();
            QTRY_COMPARE(pixel(fixture.item()),QColor(color));
        }
        fixture.source.state="NeedsAttention";Q_EMIT fixture.source.NewStatus(fixture.source.state);
        QTRY_COMPARE(pixel(fixture.item()),QColor(Qt::yellow));
        fixture.source.attention=solid(Qt::magenta);Q_EMIT fixture.source.NewAttentionIcon();
        QTRY_COMPARE(pixel(fixture.item()),QColor(Qt::magenta));
        fixture.source.state="Active";Q_EMIT fixture.source.NewStatus(fixture.source.state);
        QTRY_COMPARE(pixel(fixture.item()),QColor(Qt::blue));
    }
    void sameFileNameIsReloaded() {
        ImageFixture fixture;QTemporaryDir directory;QVERIFY(directory.isValid());
        const auto path=directory.filePath("live.bmp");QVERIFY(solid(Qt::blue).save(path,"BMP"));
        fixture.source.named=path;Q_EMIT fixture.source.NewIcon();
        QTRY_VERIFY(fixture.item() && !fixture.item()->icon().isNull());
        QCOMPARE(pixel(fixture.item()),QColor(Qt::blue));
        const auto stamp=QFileInfo(path).lastModified();
        QVERIFY(solid(Qt::green).save(path,"BMP"));
        QFile file(path);QVERIFY(file.open(QIODevice::ReadWrite));QVERIFY(file.setFileTime(stamp,QFileDevice::FileModificationTime));file.close();
        QSignalSpy changed(fixture.item(),&TrayItem::changed);Q_EMIT fixture.source.NewIcon();
        QTRY_VERIFY(changed.count()>0);
        QCOMPARE(pixel(fixture.item()),QColor(Qt::green));
    }
    void overlayIsComposedAndRemoved() {
        ImageFixture fixture;QTRY_VERIFY(fixture.item() && !fixture.item()->icon().isNull());
        fixture.source.overlay=solid(Qt::red);Q_EMIT fixture.source.NewOverlayIcon();
        QTRY_COMPARE(pixel(fixture.item(),27,27),QColor(Qt::red));
        QCOMPARE(pixel(fixture.item(),4,4),QColor(Qt::blue));
        fixture.source.overlay={};Q_EMIT fixture.source.NewOverlayIcon();
        QTRY_COMPARE(pixel(fixture.item(),27,27),QColor(Qt::blue));
    }
    void standardPropertiesChangedRefreshesIcon() {
        ImageFixture fixture;QTRY_VERIFY(fixture.item() && !fixture.item()->icon().isNull());
        fixture.source.normal=solid(Qt::cyan);
        auto signal=QDBusMessage::createSignal("/StatusNotifierItem","org.freedesktop.DBus.Properties","PropertiesChanged");
        signal << QStringLiteral("org.kde.StatusNotifierItem") << QVariantMap{} << QStringList{"IconPixmap"};
        QVERIFY(fixture.producer.send(signal));
        QTRY_COMPARE(pixel(fixture.item()),QColor(Qt::cyan));
    }
};
// Composite the transparent tray surface over the preview card, as the real
// compositor does for a popup. This canvas is used only by the visual fixture.
class TrayPreviewCanvas : public TrayFlyout
{
public:
    TrayPreviewCanvas(TrayHost *host,QWidget *parent,const QColor &background)
        : TrayFlyout(host,parent),m_background(background) { setWindowFlags(Qt::Widget); }
protected:
    void paintEvent(QPaintEvent *event) override {
        TrayFlyout::paintEvent(event);
        QPainter painter(this);painter.setCompositionMode(QPainter::CompositionMode_DestinationOver);
        painter.fillRect(rect(),m_background);
    }
private:
    QColor m_background;
};

// Optional visual fixture. Assets are supplied externally; no client artwork,
// application identities or credentials are part of the regression source.
int preview(QApplication &app,const QString &assets,const QString &output,bool light)
{
    namespace Ui=Karyo::Ui;
    qDBusRegisterMetaType<WireImage>();qDBusRegisterMetaType<WireImages>();
    Ui::applyStyle();Ui::Theme::setScheme(light?Ui::ColorScheme::Light:Ui::ColorScheme::Dark);
    const auto &theme=Ui::Theme::current();
    if (!QDir().mkpath(output)) return 21;
    ImageFixture fixture;
    QWidget window;
    window.setWindowTitle(QStringLiteral("Tray icon preview"));
    auto palette=window.palette();palette.setColor(QPalette::Window,theme.desk);
    palette.setColor(QPalette::WindowText,theme.text);window.setPalette(palette);window.setAutoFillBackground(true);
    auto *outer=new QVBoxLayout(&window);outer->addStretch();
    auto *card=new QWidget(&window);card->setFixedSize(720,330);card->setObjectName("previewCard");
    card->setStyleSheet(QStringLiteral("#previewCard { background: %1; border: 1px solid %2; border-radius: 12px; }")
        .arg(theme.win.name(),theme.edge.name(QColor::HexArgb)));
    auto *body=new QVBoxLayout(card);body->setContentsMargins(26,20,26,20);body->setSpacing(8);
    auto *heading=new QLabel(QString::fromUtf8("Родной значок в системном трее"),card);
    heading->setFont(Ui::headingFont(22));body->addWidget(heading);
    auto *row=new QHBoxLayout;body->addLayout(row,1);
    auto *nativeColumn=new QVBoxLayout;row->addLayout(nativeColumn,1);
    auto *nativeLabel=new QLabel(QString::fromUtf8("В оболочке — 20 px"),card);
    nativeLabel->setFont(Ui::bodyFont(13));nativeLabel->setAlignment(Qt::AlignCenter);nativeColumn->addWidget(nativeLabel);
    auto *flyout=new TrayPreviewCanvas(&fixture.host,card,theme.win);
    nativeColumn->addWidget(flyout,0,Qt::AlignCenter);nativeColumn->addStretch();
    auto *largeColumn=new QVBoxLayout;row->addLayout(largeColumn,1);
    auto *largeLabel=new QLabel(QString::fromUtf8("Увеличено для сравнения"),card);
    largeLabel->setFont(Ui::bodyFont(13));largeLabel->setAlignment(Qt::AlignCenter);largeColumn->addWidget(largeLabel);
    auto *large=new QLabel(card);large->setFixedSize(128,128);large->setAlignment(Qt::AlignCenter);
    largeColumn->addWidget(large,0,Qt::AlignCenter);largeColumn->addStretch();
    auto *caption=new QLabel(card);caption->setFont(Ui::bodyFont(16,QFont::DemiBold));body->addWidget(caption);
    outer->addWidget(card,0,Qt::AlignCenter);outer->addStretch();window.showFullScreen();
    const QStringList states{"normal","unread","mention"};
    const QStringList captions{QString::fromUtf8("Нет новых сообщений"),QString::fromUtf8("Есть непрочитанные сообщения"),QString::fromUtf8("Есть упоминание")};
    const auto pixels=[](QImage image) {
        image=image.convertToFormat(QImage::Format_ARGB32);
        image.setDevicePixelRatio(1);image.setColorSpace(QColorSpace());
        return image; // SNI carries ARGB bytes, not PNG color-space/DPI metadata.
    };
    int step=-1;QImage expected;bool capturing=false;
    const auto advance=[&] {
        ++step;
        if (step==states.size()) { QTextStream(stdout)<<"PASS: three native tray states captured\n";app.exit(0);return; }
        const auto stem=QDir(assets).filePath(states[step]);
        fixture.source.normal=QImage(stem+"@2x.png");
        if (fixture.source.normal.isNull()) fixture.source.normal=QImage(stem+".png");
        if (fixture.source.normal.isNull()) {app.exit(22);return;}
        fixture.source.normalSmall=QImage(stem+".png");
        expected=pixels(QPixmap::fromImage(fixture.source.normal).toImage());
        Q_EMIT fixture.source.NewIcon();capturing=false;
    };
    QTimer poll;poll.setInterval(40);
    QObject::connect(&poll,&QTimer::timeout,&app,[&] {
        if (step<0 || step>=states.size() || capturing || !fixture.item()) return;
        auto image=pixels(fixture.item()->icon().pixmap(QSize(32,32)).toImage());
        if (image!=expected) return; // Capture only the icon received back through SNI.
        capturing=true;caption->setText(captions[step]);
        large->setPixmap(QPixmap::fromImage(image).scaled(128,128,Qt::KeepAspectRatio,Qt::FastTransformation));
        QTimer::singleShot(350,&app,[&] {
            const auto size=window.screen()->size();
            const auto region=QStringLiteral("%1,%2 800x390").arg((size.width()-800)/2).arg((size.height()-390)/2);
            const auto path=QDir(output).filePath(states[step]+".png");
            if (QProcess::execute("grim",{"-g",region,path})) {app.exit(23);return;}
            advance();
        });
    });
    poll.start();QTimer::singleShot(200,&app,advance);
    QTimer::singleShot(15000,&app,[&]{app.exit(24);});
    return app.exec();
}

int main(int argc,char **argv)
{
    QApplication app(argc,argv);
    if (app.arguments().value(1)==QLatin1String("--preview"))
        return preview(app,app.arguments().value(2),app.arguments().value(3),app.arguments().contains("--light"));
    TrayIconsTest test;return QTest::qExec(&test,argc,argv);
}
#include "trayicontest.moc"
