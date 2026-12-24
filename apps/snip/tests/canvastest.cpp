// SPDX-License-Identifier: GPL-3.0-or-later
#include "canvas.h"
#include "capture.h"
#include "snipwindow.h"
#include <karyo/ui/style.h>
#include <QInputMethodEvent>
#include <QMessageBox>
#include <QPlainTextEdit>

#include <QSignalSpy>
#include <QTemporaryDir>
#include <QSettings>
#include <QtTest>

class CanvasTest : public QObject {
    Q_OBJECT
private:
    QTemporaryDir m_settings;
    static void drag(Canvas &canvas, QPoint from, QPoint to) {
        QTest::mousePress(&canvas, Qt::LeftButton, {}, from);
        QTest::mouseMove(&canvas, to);
        QTest::mouseRelease(&canvas, Qt::LeftButton, {}, to);
    }
    static bool write(const QString &path, const QByteArray &data) {
        QFile file(path);
        return file.open(QIODevice::WriteOnly) && file.write(data) == data.size();
    }
    static QByteArray read(const QString &path) {
        QFile file(path);
        return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
    }
    static QImage picture(const QString &path) {
        return QImage(path).convertToFormat(QImage::Format_ARGB32_Premultiplied);
    }
    static QImage blank() {
        QImage image(400,300,QImage::Format_ARGB32_Premultiplied); image.fill(Qt::white);
        return image;
    }
    static void clickCopy(SnipWindow &window) {
        QAbstractButton *copy=nullptr;
        for (auto *button: window.findChildren<QAbstractButton *>())
            if (button->text()==QStringLiteral("Copy")) copy=button;
        QVERIFY(copy && copy->isVisible() && copy->isEnabled());
        QTest::mouseClick(copy,Qt::LeftButton);
    }
    // A Pictures folder and a wl-copy of the test's own, not the user's.
    struct Desk {
        QTemporaryDir root;
        const QByteArray searchPath=qgetenv("PATH");
        const QString shots=root.filePath(QStringLiteral("Pictures/Screenshots"));
        const QString copied=root.filePath(QStringLiteral("clipboard.png"));
        QString userDirs;
        bool prepare(const QString &config) {
            userDirs=config+QStringLiteral("/user-dirs.dirs");
            const QString pictures=root.filePath(QStringLiteral("Pictures"));
            const QString command=root.filePath(QStringLiteral("wl-copy"));
            if (!QDir().mkpath(pictures) || !write(userDirs,"XDG_PICTURES_DIR=\""+pictures.toUtf8()+"\"\n")
                || !write(command,"#!/bin/sh\nexec /bin/cat > \"$KARYO_QA_CAPTURE_PATH\"\n")
                || !QFile::setPermissions(command,QFile::ReadOwner|QFile::WriteOwner|QFile::ExeOwner))
                return false;
            qputenv("PATH",root.path().toUtf8()+":"+searchPath);
            qputenv("KARYO_QA_CAPTURE_PATH",copied.toUtf8());
            return QStandardPaths::writableLocation(QStandardPaths::PicturesLocation)==pictures;
        }
        QStringList files() const { return QDir(shots).entryList(QDir::Files); }
        ~Desk() { qputenv("PATH",searchPath); QFile::remove(userDirs); }
    };
    // Dismisses message boxes, which would otherwise block the test, and keeps their texts.
    struct Dialogs {
        QStringList texts;
        QTimer timer;
        Dialogs() {
            QObject::connect(&timer,&QTimer::timeout,&timer,[this] {
                if (auto *box=qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                    texts.append(box->text());
                    box->reject();
                }
            });
            timer.start(10);
        }
    };
private Q_SLOTS:
    void initTestCase() {
        QVERIFY(m_settings.isValid());
        qputenv("XDG_CONFIG_HOME", m_settings.path().toUtf8());
        QApplication::setOrganizationName(QStringLiteral("openkaryon"));
        QApplication::setApplicationName(QStringLiteral("karyo-snip"));
        Karyo::Ui::applyStyle();
    }
    void prototypePreferencesRemainReadable() {
        QSettings legacy(QSettings::NativeFormat, QSettings::UserScope,
                         QStringLiteral("openkaryon"), QStringLiteral("openkaryon-snip"));
        legacy.setValue(QStringLiteral("strokeWidth"), 7);
        legacy.setValue(QStringLiteral("textSize"), 33);
        legacy.sync();
        SnipWindow window;
        auto *canvas = window.findChild<Canvas *>();
        QVERIFY(canvas);
        QCOMPARE(canvas->strokeWidth(), 7);
        QCOMPARE(canvas->textSize(), 33);
        legacy.clear();
    }
    void editorSavesOnlyOnRequest() {
        QTemporaryDir dir;
        const QString path=dir.filePath(QStringLiteral("edited.png"));
        QImage base(640,400,QImage::Format_ARGB32_Premultiplied);
        base.fill(QColor("#edf1f5"));
        SnipWindow window;
        window.resize(1100,720);
        window.showCapture(base,path,false);
        window.show(); window.activateWindow();
        QTest::qWait(30);
        QVERIFY(!QFileInfo::exists(path));
        auto *canvas=window.findChild<Canvas *>();
        QVERIFY(canvas);
        QTest::keyClick(&window, Qt::Key_T);
        QTest::mouseClick(canvas,Qt::LeftButton,{},canvas->rect().center());
        auto *editor=canvas->findChild<QPlainTextEdit *>(QStringLiteral("inlineTextEditor"));
        QVERIFY(editor && editor->isVisible());
        QVERIFY(!QApplication::activeModalWidget());
        QTest::keyClicks(editor,"Test annotation paint crop vcrhapbt");
        QCOMPARE(editor->toPlainText(),QStringLiteral("Test annotation paint crop vcrhapbt"));
        // Save commits the inline draft without opening a text dialog.
        QVERIFY(!QFileInfo::exists(path));
        QAbstractButton *saveButton=nullptr;
        for (auto *button: window.findChildren<QAbstractButton *>())
            if (button->text()==QStringLiteral("Save")) saveButton=button;
        QVERIFY(saveButton);
        QVERIFY(saveButton->isEnabled());
        QTest::mouseClick(saveButton,Qt::LeftButton);
        QTRY_VERIFY(QFileInfo::exists(path));
        QCOMPARE(QImage(path).convertToFormat(canvas->image().format()),canvas->image());
        if (!qEnvironmentVariableIsEmpty("KARYO_SNIP_QA_IMAGE"))
            window.grab().save(qEnvironmentVariable("KARYO_SNIP_QA_IMAGE"));
        QVERIFY(window.close()); // Saving clears the dirty state.
    }
    void colorsTextAndHistory() {
        Canvas canvas;
        canvas.resize(432, 332); // 400x300 image at (16,16), exactly 1:1.
        QImage base(400, 300, QImage::Format_ARGB32_Premultiplied);
        base.fill(Qt::white);
        canvas.setImage(base);
        canvas.show();
        canvas.setTool(Canvas::Tool::Box);
        canvas.setColor(Qt::red);
        drag(canvas, {40,40}, {180,120});
        const QImage red = canvas.image();
        QCOMPARE(red.pixelColor(24,50), QColor(Qt::red));
        QCOMPARE(red.pixelColor(50,50), QColor(Qt::white)); // outline, no fill
        canvas.setTool(Canvas::Tool::Arrow);
        canvas.setColor(Qt::blue);
        drag(canvas, {50,200}, {250,200});
        const QImage arrow = canvas.image();
        QCOMPARE(arrow.pixelColor(24,50), QColor(Qt::red));
        QCOMPARE(arrow.pixelColor(80,184), QColor(Qt::blue));
        canvas.setTool(Canvas::Tool::Text);
        canvas.addText({184,34}, QStringLiteral("Русский\nText"));
        const QImage annotated = canvas.image();
        QVERIFY(annotated != arrow);
        canvas.undo();
        QCOMPARE(canvas.image(), arrow);
        canvas.redo();
        QCOMPARE(canvas.image(), annotated);
        canvas.undo();
        canvas.addText({200,50}, QStringLiteral("   "));
        QCOMPARE(canvas.image(), arrow);
        QVERIFY(canvas.canRedo()); // cancelled/empty text creates no action
        canvas.undo();
        QCOMPARE(canvas.image(), red);
        canvas.undo();
        QCOMPARE(canvas.image(), base);
    }
    void saveShortcutCommitsInlineText() {
        QTemporaryDir dir;
        const QString path=dir.filePath(QStringLiteral("shortcut.png"));
        QImage base(400,300,QImage::Format_ARGB32_Premultiplied); base.fill(Qt::white);
        SnipWindow window; window.resize(1100,720); window.showCapture(base,path,false);
        window.show(); window.activateWindow(); QTest::qWait(20);
        auto *canvas=window.findChild<Canvas *>();
        auto *crop=window.findChild<QAbstractButton *>(QStringLiteral("tool-4"));
        auto *pen=window.findChild<QAbstractButton *>(QStringLiteral("tool-0"));
        QVERIFY(crop && pen);
        QVERIFY(crop->mapTo(&window,QPoint()).x()<pen->mapTo(&window,QPoint()).x());
        QTest::keyClick(&window,Qt::Key_T);
        QTest::mouseClick(canvas,Qt::LeftButton,{},canvas->rect().center());
        auto *editor=canvas->findChild<QPlainTextEdit *>();
        QVERIFY(editor->isVisible());
        QTest::keyClicks(editor,"Inline save");
        QTest::keyClick(editor,Qt::Key_S,Qt::ControlModifier);
        QTRY_VERIFY(QFileInfo::exists(path));
        QVERIFY(!editor->isVisible());
        QVERIFY(canvas->image()!=base);
        QCOMPARE(QImage(path).convertToFormat(canvas->image().format()),canvas->image());
        QVERIFY(window.close());
    }
    void captureCopySavesCopiesAndCloses() {
        Desk desk; QVERIFY(desk.prepare(m_settings.path()));
        Dialogs dialogs;
        const QString path=Capture::newPath();
        SnipWindow window; window.closeOnCopy(); window.resize(1100,720);
        window.showCapture(blank(),path,false);
        window.show(); window.activateWindow(); QTest::qWait(20);
        QVERIFY(desk.files().isEmpty());
        // Another capture took the name while this one was being marked up.
        QVERIFY(write(path,"other"));
        auto *canvas=window.findChild<Canvas *>();
        QTest::keyClick(&window,Qt::Key_T);
        QTest::mouseClick(canvas,Qt::LeftButton,{},canvas->rect().center());
        auto *editor=canvas->findChild<QPlainTextEdit *>();
        QVERIFY(editor->isVisible());
        QTest::keyClicks(editor,"Unfinished text");
        clickCopy(window);
        QVERIFY(!window.isVisible());
        QCOMPARE(dialogs.texts,QStringList());
        const QImage marked=canvas->image();
        QVERIFY(marked!=blank());
        QCOMPARE(picture(desk.copied),marked);
        QCOMPARE(read(path),QByteArray("other"));
        QStringList files=desk.files();
        QCOMPARE(files.size(),2);
        QVERIFY(files.removeOne(QFileInfo(path).fileName()));
        QCOMPARE(picture(desk.shots+QLatin1Char('/')+files.first()),marked);
    }
    void captureCopyKeepsTheQuickCapture() {
        // The editor opened from the notice: the unedited picture is saved already.
        Desk desk; QVERIFY(desk.prepare(m_settings.path()));
        Dialogs dialogs;
        const QString path=Capture::newPath();
        QString error;
        QVERIFY2(Capture::save(blank(),path,&error),qPrintable(error));
        const QByteArray original=read(path);
        for (const bool edited : {false,true}) {
            SnipWindow window; window.closeOnCopy();
            window.showCapture(blank(),path); window.show();
            auto *canvas=window.findChild<Canvas *>();
            if (edited) canvas->addText({40,40},QStringLiteral("Note"));
            clickCopy(window);
            QVERIFY(!window.isVisible());
            QCOMPARE(picture(desk.copied),canvas->image());
            QCOMPARE(desk.files().size(),edited ? 2 : 1);
            QCOMPARE(read(path),original);
        }
        QCOMPARE(dialogs.texts,QStringList());
    }
    void captureCopyFailureKeepsTheEditor() {
        Desk desk; QVERIFY(desk.prepare(m_settings.path()));
        Dialogs dialogs;
        QVERIFY(write(desk.shots,"in the way")); // A file where the folder belongs.
        SnipWindow window; window.closeOnCopy();
        window.showCapture(blank(),Capture::newPath(),false); window.show();
        auto *canvas=window.findChild<Canvas *>();
        canvas->addText({40,40},QStringLiteral("Note"));
        const QImage marked=canvas->image();
        clickCopy(window);
        QVERIFY(window.isVisible());
        QCOMPARE(dialogs.texts.size(),1);
        QVERIFY2(dialogs.texts.first().contains(QStringLiteral("could not be written")),qPrintable(dialogs.texts.first()));
        QCOMPARE(canvas->image(),marked);
        QVERIFY(canvas->canUndo());
        QCOMPARE(picture(desk.copied),marked);
        QVERIFY(!window.close()); // Still unsaved, so closing asks.
        QCOMPARE(dialogs.texts.size(),2);
        QVERIFY(QFile::remove(desk.shots));
        clickCopy(window);
        QVERIFY(!window.isVisible());
        QCOMPARE(dialogs.texts.size(),2);
        QCOMPARE(desk.files().size(),1);
        QCOMPARE(picture(desk.shots+QLatin1Char('/')+desk.files().first()),marked);
    }
    void ordinaryCopyOnlyCopies() {
        Desk desk; QVERIFY(desk.prepare(m_settings.path()));
        SnipWindow window;
        window.showCapture(blank(),Capture::newPath(),false); window.show();
        clickCopy(window);
        QVERIFY(window.isVisible());
        QCOMPARE(picture(desk.copied),blank());
        QCOMPARE(desk.files(),QStringList());
    }
    void blurIsExportedAndUndoable() {
        Canvas canvas;
        canvas.resize(232, 232);
        QImage base(200, 200, QImage::Format_ARGB32_Premultiplied);
        for (int y = 0; y < 200; ++y)
            for (int x = 0; x < 200; ++x)
                base.setPixelColor(x,y, ((x+y)%2) ? Qt::white : Qt::black);
        canvas.setImage(base);
        canvas.show();
        canvas.setTool(Canvas::Tool::Blur);
        drag(canvas, {56,56}, {176,176});
        const QImage blurred = canvas.image();
        QVERIFY(blurred != base);
        for (int y=65; y<135; ++y)
            for (int x=65; x<135; ++x)
                QVERIFY(qAbs(qRed(blurred.pixel(x,y)) - 127) < 4);
        QCOMPARE(blurred.copy(0,0,200,35), base.copy(0,0,200,35));
        canvas.undo();
        QCOMPARE(canvas.image(), base);
        canvas.redo();
        QCOMPARE(canvas.image(), blurred);
        QTemporaryDir dir;
        QString error;
        const QString path=dir.filePath(QStringLiteral("blur.png"));
        QVERIFY2(Capture::save(blurred,path,&error), qPrintable(error));
        QCOMPARE(QImage(path).convertToFormat(blurred.format()), blurred);
        canvas.setTool(Canvas::Tool::Box);
        canvas.setColor(Qt::red);
        drag(canvas,{76,76},{156,156});
        QCOMPARE(canvas.image().pixelColor(60,90), QColor(Qt::red)); // later action stays sharp
        canvas.undo();
        QCOMPARE(canvas.image(), blurred);
    }
    void cropAndScaledCoordinates() {
        Canvas canvas;
        canvas.resize(232,182); // image displayed at half size
        QImage base(400,300,QImage::Format_ARGB32_Premultiplied);
        base.fill(Qt::white);
        canvas.setImage(base);
        canvas.show();
        canvas.setTool(Canvas::Tool::Crop);
        drag(canvas,{41,41},{191,141});
        QCOMPARE(canvas.image(), base); // The crop is still an adjustable draft.
        QTest::keyClick(&canvas, Qt::Key_Return);
        QCOMPARE(canvas.image().size(), QSize(300,200));
        canvas.setTool(Canvas::Tool::Box);
        canvas.setColor(Qt::green);
        drag(canvas,{26,34},{106,94});
        QVERIFY(canvas.image() != base.copy(50,50,300,200));
        canvas.undo();
        QCOMPARE(canvas.image(), base.copy(50,50,300,200));
        canvas.undo();
        QCOMPARE(canvas.image(), base);
        QVERIFY(canvas.canRedo());
        canvas.setImage(base);
        QVERIFY(!canvas.canUndo());
        QVERIFY(!canvas.canRedo());
    }
    void editableArrowsAndBoxes() {
        Canvas canvas;
        canvas.resize(432,332);
        QImage base(400,300,QImage::Format_ARGB32_Premultiplied); base.fill(Qt::white);
        canvas.setImage(base); canvas.show();
        canvas.setTool(Canvas::Tool::Arrow); canvas.setColor(Qt::red);
        drag(canvas,{56,76},{216,76});
        const QImage original=canvas.image();
        // Endpoint drag rotates and extends the arrow, as one undoable edit.
        drag(canvas,{216,76},{276,126});
        const QImage resized=canvas.image();
        QVERIFY(resized!=original);
        canvas.undo(); QCOMPARE(canvas.image(),original);
        canvas.redo(); QCOMPARE(canvas.image(),resized);
        canvas.setTool(Canvas::Tool::Select);
        drag(canvas,{120,90},{140,120});
        const QImage moved=canvas.image();
        QVERIFY(moved!=resized);
        canvas.undo(); QCOMPARE(canvas.image(),resized);
        canvas.setTool(Canvas::Tool::Box); canvas.setColor(Qt::blue);
        drag(canvas,{50,180},{150,250});
        const QImage box=canvas.image();
        drag(canvas,{150,250},{200,280});
        const QImage stretched=canvas.image();
        if (!qEnvironmentVariableIsEmpty("KARYO_SNIP_QA_DIR"))
            canvas.grab().save(QDir(qEnvironmentVariable("KARYO_SNIP_QA_DIR")).filePath(QStringLiteral("box-handles.png")));
        QVERIFY(stretched!=box);
        QCOMPARE(stretched.pixelColor(184,220),QColor(Qt::blue));
        canvas.undo(); QCOMPARE(canvas.image(),box);
        canvas.redo(); QCOMPARE(canvas.image(),stretched);
        // Side handle changes only width; dragging the interior moves it.
        drag(canvas,{200,230},{220,230});
        const QImage side=canvas.image(); QVERIFY(side!=stretched);
        drag(canvas,{100,220},{120,200});
        const QImage translated=canvas.image(); QVERIFY(translated!=side);
        canvas.setColor(Qt::green);
        const QImage recolored=canvas.image(); QVERIFY(recolored!=translated);
        QTest::keyClick(&canvas,Qt::Key_Delete);
        const QImage deleted=canvas.image(); QVERIFY(deleted!=recolored);
        canvas.undo(); QCOMPARE(canvas.image(),recolored);
        canvas.undo(); QCOMPARE(canvas.image(),translated);
    }
    void cropIsAdjustableUntilEnter() {
        Canvas canvas;
        canvas.resize(432,332);
        QImage base(400,300,QImage::Format_ARGB32_Premultiplied);
        for (int y=0;y<300;++y) for (int x=0;x<400;++x) base.setPixelColor(x,y,QColor(x%256,y%256,100));
        canvas.setImage(base); canvas.show(); canvas.setTool(Canvas::Tool::Crop);
        drag(canvas,{56,56},{216,156});
        QCOMPARE(canvas.image(),base); QVERIFY(!canvas.canUndo());
        drag(canvas,{216,156},{256,196}); // bottom-right handle
        drag(canvas,{120,100},{140,110}); // move the crop
        if (!qEnvironmentVariableIsEmpty("KARYO_SNIP_QA_DIR"))
            canvas.grab().save(QDir(qEnvironmentVariable("KARYO_SNIP_QA_DIR")).filePath(QStringLiteral("crop-handles.png")));
        QCOMPARE(canvas.image(),base);
        QTest::keyClick(&canvas,Qt::Key_Return);
        QCOMPARE(canvas.image(),base.copy(60,50,200,140));
        canvas.undo(); QCOMPARE(canvas.image(),base);
        canvas.redo(); QCOMPARE(canvas.image(),base.copy(60,50,200,140));
        canvas.undo();
        drag(canvas,{56,56},{216,156});
        QTest::keyClick(&canvas,Qt::Key_Escape);
        QTest::keyClick(&canvas,Qt::Key_Return);
        QCOMPARE(canvas.image(),base); QVERIFY(!canvas.canUndo());
    }
    void cropBetweenPixelsKeepsSelectedExtent_data() {
        QTest::addColumn<int>("scale");
        QTest::newRow("scale 1") << 1;
        QTest::newRow("scale 2") << 2;
    }
    void cropBetweenPixelsKeepsSelectedExtent() {
        QFETCH(int, scale);
        QImage pixels(400,300,QImage::Format_ARGB32_Premultiplied);
        for (int y=0;y<300;++y) for (int x=0;x<400;++x) pixels.setPixelColor(x,y,QColor(x%256,y%256,100));
        QImage source=pixels;
        source.setDevicePixelRatio(scale);
        Canvas canvas;
        canvas.resize(433,333); // 1:1 at (16.5,16.5), so the pointer falls between pixels.
        canvas.setImage(source); canvas.show(); canvas.setTool(Canvas::Tool::Crop);
        drag(canvas,{56,56},{156,136});
        QTest::keyClick(&canvas,Qt::Key_Escape);
        QCOMPARE(canvas.image(),pixels); QVERIFY(!canvas.canUndo());
        drag(canvas,{56,56},{156,136});
        QTest::keyClick(&canvas,Qt::Key_Return);
        const QImage cropped=pixels.copy(40,40,100,80);
        QCOMPARE(canvas.image(),cropped);
        QTemporaryDir dir;
        QString error;
        const QString path=dir.filePath(QStringLiteral("crop.png"));
        QVERIFY2(Capture::save(canvas.image(),path,&error), qPrintable(error));
        QCOMPARE(QImage(path).convertToFormat(cropped.format()),cropped);
        canvas.undo(); QCOMPARE(canvas.image(),pixels);
        canvas.redo(); QCOMPARE(canvas.image(),cropped);
        source.setDevicePixelRatio(1);
        QCOMPARE(source,pixels);
    }
    void editingAnObjectCutByTheCrop_data() { cropBetweenPixelsKeepsSelectedExtent_data(); }
    void editingAnObjectCutByTheCrop() {
        QFETCH(int, scale);
        QImage base(400,300,QImage::Format_ARGB32_Premultiplied); base.fill(Qt::white);
        QImage source=base;
        source.setDevicePixelRatio(scale);
        Canvas canvas;
        canvas.resize(432,332);
        canvas.setImage(source); canvas.show();
        canvas.setTool(Canvas::Tool::Box); canvas.setColor(Qt::red); canvas.setWidth(4);
        drag(canvas,{56,56},{216,156}); // image (40,40)-(200,140)
        canvas.setTool(Canvas::Tool::Crop);
        drag(canvas,{116,36},{316,236}); // image (100,20)-(300,220), now shown at (116,66)
        QTest::keyClick(&canvas,Qt::Key_Return);
        const QImage cropped=canvas.image();
        QCOMPARE(cropped.size(),QSize(200,200));
        canvas.setTool(Canvas::Tool::Select);
        QTest::mouseClick(&canvas,Qt::LeftButton,{}, {166,86}); // select by the top edge
        QCOMPARE(canvas.image(),cropped);
        QTest::mouseClick(&canvas,Qt::LeftButton,{}, {219,136}); // 3 px beside the right handle
        QCOMPARE(canvas.image(),cropped);
        QTest::keyClick(&canvas,Qt::Key_Right);
        QCOMPARE(canvas.image().pixelColor(98,50),QColor(Qt::white));
        QCOMPARE(canvas.image().pixelColor(102,50),QColor(Qt::red));
        canvas.undo(); QCOMPARE(canvas.image(),cropped);
        QTest::mouseClick(&canvas,Qt::LeftButton,{}, {166,86});
        drag(canvas,{216,136},{236,136});
        QCOMPARE(canvas.image().pixelColor(120,50),QColor(Qt::red));
        QCOMPARE(canvas.image().pixelColor(0,50),QColor(Qt::white)); // the hidden edge stays outside
        canvas.undo(); QCOMPARE(canvas.image(),cropped);
        // Selecting added no history: only the crop and the box remain.
        canvas.undo(); QCOMPARE(canvas.image().size(),base.size());
        canvas.undo(); QCOMPARE(canvas.image(),base); QVERIFY(!canvas.canUndo());
    }
    void keysDuringHeldDragKeepHistory() {
        Canvas canvas;
        canvas.resize(432,332);
        QImage base(400,300,QImage::Format_ARGB32_Premultiplied); base.fill(Qt::white);
        for (const Qt::Key key : {Qt::Key_Delete, Qt::Key_Right}) {
            canvas.setImage(base); canvas.show();
            canvas.setTool(Canvas::Tool::Box); canvas.setColor(Qt::red);
            drag(canvas,{56,56},{216,156});
            const QImage box=canvas.image();
            QTest::mousePress(&canvas,Qt::LeftButton,{}, {100,100});
            QTest::keyClick(&canvas,key);
            const QImage edited=canvas.image(); QVERIFY(edited!=box);
            QTest::mouseRelease(&canvas,Qt::LeftButton,{}, {140,120});
            QCOMPARE(canvas.image(),edited);
            canvas.undo(); QCOMPARE(canvas.image(),box);
            canvas.undo(); QCOMPARE(canvas.image(),base); QVERIFY(!canvas.canUndo());
        }
        canvas.setImage(base);
        canvas.setTool(Canvas::Tool::Crop);
        drag(canvas,{56,56},{216,156});
        QTest::mousePress(&canvas,Qt::LeftButton,{}, {120,100});
        QTest::keyClick(&canvas,Qt::Key_Return);
        QTest::mouseRelease(&canvas,Qt::LeftButton,{}, {160,120});
        QTest::keyClick(&canvas,Qt::Key_Return); // no draft is left to apply
        QCOMPARE(canvas.image(),base.copy(40,40,160,100));
        canvas.undo(); QCOMPARE(canvas.image(),base); QVERIFY(!canvas.canUndo());
    }
    void inlineTextAcceptCancelAndReedit() {
        Canvas canvas;
        canvas.resize(432,332);
        QImage base(400,300,QImage::Format_ARGB32_Premultiplied); base.fill(Qt::white);
        canvas.setImage(base); canvas.show(); canvas.setTool(Canvas::Tool::Text);
        QTest::mouseClick(&canvas,Qt::LeftButton,{}, {50,50});
        auto *editor=canvas.findChild<QPlainTextEdit *>(QStringLiteral("inlineTextEditor"));
        QVERIFY(editor && editor->isVisible());
        QTest::keyClicks(editor,"Cancelled"); QTest::keyClick(editor,Qt::Key_Escape);
        QCOMPARE(canvas.image(),base); QVERIFY(!canvas.canUndo());
        QTest::mouseClick(&canvas,Qt::LeftButton,{}, {50,50});
        QInputMethodEvent ime;
        ime.setCommitString(QStringLiteral("Привет")); QApplication::sendEvent(editor,&ime);
        QTest::keyClick(editor,Qt::Key_Return,Qt::ShiftModifier);
        QTest::keyClicks(editor,"Second line");
        QCOMPARE(editor->toPlainText(),QStringLiteral("Привет\nSecond line"));
        if (!qEnvironmentVariableIsEmpty("KARYO_SNIP_QA_DIR"))
            canvas.grab().save(QDir(qEnvironmentVariable("KARYO_SNIP_QA_DIR")).filePath(QStringLiteral("inline-text.png")));
        QTest::keyClick(editor,Qt::Key_Return);
        QVERIFY(!editor->isVisible());
        const QImage text=canvas.image(); QVERIFY(text!=base);
        QTest::mouseDClick(&canvas,Qt::LeftButton,{}, {60,60});
        QVERIFY(editor->isVisible());
        QCOMPARE(editor->toPlainText(),QStringLiteral("Привет\nSecond line"));
        QTest::keyClicks(editor,"Changed"); QTest::keyClick(editor,Qt::Key_Return);
        const QImage edited=canvas.image(); QVERIFY(edited!=text);
        canvas.undo(); QCOMPARE(canvas.image(),text);
        canvas.redo(); QCOMPARE(canvas.image(),edited);
        canvas.undo(); canvas.undo(); QCOMPARE(canvas.image(),base);
    }
    void mixedScaleAndNegativeScreenOrigins() {
        QImage left(100,100,QImage::Format_ARGB32_Premultiplied); left.fill(Qt::red);
        QImage right(200,200,QImage::Format_ARGB32_Premultiplied); right.fill(Qt::blue);
        const QList<Capture::Frame> frames={{{-100,0,100,100},left},{{0,0,100,100},right}};
        const QImage joined=Capture::slice(frames,{-50,25,100,50});
        QCOMPARE(joined.size(), QSize(200,100));
        QCOMPARE(joined.pixelColor(40,40), QColor(Qt::red));
        QCOMPARE(joined.pixelColor(140,40), QColor(Qt::blue));
        QCOMPARE(Capture::slice(frames,{-200,0,120,40}).size(), QSize(20,40));
        QVERIFY(Capture::slice(frames,{200,200,50,50}).isNull());
    }
};
QTEST_MAIN(CanvasTest)
#include "canvastest.moc"
