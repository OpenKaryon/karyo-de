// SPDX-License-Identifier: GPL-3.0-or-later
#include "documentpage.h"
#include "readerwindow.h"

#include <QApplication>
#include <QDBusConnection>
#include <QEventLoop>
#include <QFile>
#include <QLineEdit>
#include <QMessageBox>
#include <QPainter>
#include <QPdfDocument>
#include <QPdfView>
#include <QPdfWriter>
#include <QProcess>
#include <QScrollBar>
#include <QSettings>
#include <QTemporaryDir>
#include <QTest>
#include <QTimer>

class ReaderTest : public QObject
{
    Q_OBJECT
private:
    QTemporaryDir m_home;
    // Runs what is queued already, such as restoring the position after show().
    static void settle()
    {
        QEventLoop loop;
        QTimer::singleShot(0, &loop, &QEventLoop::quit);
        loop.exec();
    }
    static DocumentPage *pageFor(const ReaderWindow &window, const QString &path)
    {
        for (auto *page : window.findChildren<DocumentPage *>()) {
            if (page->path() == path)
                return page;
        }
        return nullptr;
    }
    // The page field is the one that takes numbers only.
    static QLineEdit *field(const ReaderWindow &window, bool pageNumber)
    {
        for (auto *edit : window.findChildren<QLineEdit *>()) {
            if (bool(edit->validator()) == pageNumber)
                return edit;
        }
        return nullptr;
    }
    QString makeDocument(const QString &name, int pages = 2)
    {
        const QString path = m_home.filePath(name);
        QPdfWriter writer(path);
        writer.setResolution(72);
        QPainter painter(&writer);
        painter.setFont(QFont(QStringLiteral("DejaVu Sans"), 20));
        painter.drawText(100, 100, QStringLiteral("Karyo searchable first page"));
        writer.newPage();
        painter.drawText(100, 100, QStringLiteral("Second page with another Karyo match"));
        for (int page = 2; page < pages; ++page)
            writer.newPage();
        painter.end();
        return path;
    }
private Q_SLOTS:
    void initTestCase()
    {
        QVERIFY(m_home.isValid());
        qputenv("XDG_CONFIG_HOME", m_home.path().toUtf8());
        QCoreApplication::setOrganizationName(QStringLiteral("KaryoTest"));
        QCoreApplication::setApplicationName(QStringLiteral("reader-test"));
    }
    void navigationSearchAndPosition()
    {
        const QString path = makeDocument(QStringLiteral("two pages.pdf"));
        {
            DocumentPage page;
            page.resize(800, 600);
            QVERIFY2(page.open(path), qPrintable(page.error()));
            QCOMPARE(page.pageCount(), 2);
            auto *document = page.findChild<QPdfDocument *>();
            QVERIFY(document);
            const QImage image = document->render(0, QSize(600, 800));
            QVERIFY(!image.isNull());
            QVERIFY(document->getAllText(0).text().contains(QStringLiteral("Karyo")));
            page.show();
            QCoreApplication::processEvents();
            page.search(QStringLiteral("Karyo"));
            QTRY_COMPARE_WITH_TIMEOUT(page.matchCount(), 2, 10000);
            page.nextMatch(false);
            QCOMPARE(page.currentMatch(), 0);
            page.nextMatch(false);
            QCOMPARE(page.currentMatch(), 1);
            page.search(QStringLiteral("Second"));
            QTRY_COMPARE_WITH_TIMEOUT(page.matchCount(), 1, 10000);
            page.search(QString());
            QTRY_COMPARE(page.matchCount(), 0);
            page.zoomTo(1.75);
            page.goToPage(1);
            QTRY_COMPARE(page.currentPage(), 1);
            page.setSidebar(0);
            page.savePosition();
        }
        DocumentPage restored;
        QVERIFY(restored.open(path));
        restored.resize(800, 600);
        restored.show();
        QTRY_COMPARE(restored.currentPage(), 1);
        QCOMPARE(restored.fit(), DocumentPage::Fit::Custom);
        QCOMPARE(restored.zoom(), 1.75);
        QCOMPARE(restored.sidebar(), 0);
        restored.goToPage(99);
        QCOMPARE(restored.currentPage(), 1);
        restored.goToPage(-5);
        QCOMPARE(restored.currentPage(), 0);
    }
    void zoomAndResizeKeepPage()
    {
        DocumentPage page;
        page.resize(800, 600);
        QVERIFY(page.open(makeDocument(QStringLiteral("long.pdf"), 12)));
        page.show();
        settle();
        auto *view = page.findChild<QPdfView *>();
        QVERIFY(view);
        // QPdfView works out the page in view only when it scrolls.
        const auto pageInView = [&page, view] {
            view->verticalScrollBar()->setValue(view->verticalScrollBar()->value() + 1);
            return page.currentPage();
        };
        page.goToPage(8);
        QCOMPARE(pageInView(), 8);
        page.zoomTo(1.75);
        QCOMPARE(pageInView(), 8);
        page.setFit(DocumentPage::Fit::Page);
        QCOMPARE(pageInView(), 8);
        page.setFit(DocumentPage::Fit::Width);
        QCOMPARE(pageInView(), 8);
        const int before = view->viewport()->width();
        page.resize(1400, 600);
        QTRY_VERIFY(view->viewport()->width() > before);
        QCOMPARE(pageInView(), 8);
    }
    void unvisitedTabKeepsPosition()
    {
        const QString first = makeDocument(QStringLiteral("unvisited.pdf"));
        const QString second = makeDocument(QStringLiteral("visited.pdf"));
        {
            DocumentPage page;
            page.resize(800, 600);
            QVERIFY(page.open(first));
            page.show();
            settle();
            page.zoomTo(1.5);
            page.goToPage(1);
            QCOMPARE(page.currentPage(), 1);
        }
        {
            // As at startup with two files: only the last tab is ever shown.
            ReaderWindow window;
            window.openFiles({first, second});
            window.show();
            settle();
            window.close();
        }
        DocumentPage restored;
        restored.resize(800, 600);
        QVERIFY(restored.open(first));
        restored.show();
        QTRY_COMPARE(restored.currentPage(), 1);
        QCOMPARE(restored.fit(), DocumentPage::Fit::Custom);
        QCOMPARE(restored.zoom(), 1.5);
    }
    void fieldsFollowTab()
    {
        const QString first = makeDocument(QStringLiteral("fields first.pdf"));
        const QString second = makeDocument(QStringLiteral("fields second.pdf"));
        ReaderWindow window;
        window.openFiles({first});
        window.show();
        window.activateWindow();
        QVERIFY(QTest::qWaitForWindowActive(&window));
        settle();
        DocumentPage *page = pageFor(window, first);
        QLineEdit *find = field(window, false);
        QLineEdit *number = field(window, true);
        QVERIFY(page && find && number);

        find->setText(QStringLiteral("Karyo"));
        QTRY_COMPARE_WITH_TIMEOUT(page->matchCount(), 2, 10000);
        page->nextMatch(false);

        // A number past the end shows the page it led to.
        page->goToPage(1);
        number->setFocus();
        number->selectAll();
        QTest::keyClicks(number, QStringLiteral("99"));
        QTest::keyClick(number, Qt::Key_Return);
        QCOMPARE(page->currentPage(), 1);
        QCOMPARE(number->text(), QStringLiteral("2"));

        // An unfinished number and the search stay out of the other tab.
        number->setFocus();
        QVERIFY(number->hasFocus());
        number->selectAll();
        QTest::keyClicks(number, QStringLiteral("7"));
        window.openFiles({second});
        QCOMPARE(number->text(), QStringLiteral("1"));
        QVERIFY(find->text().isEmpty());

        window.openFiles({first});
        QCOMPARE(number->text(), QStringLiteral("2"));
        QCOMPARE(find->text(), QStringLiteral("Karyo"));
        QCOMPARE(page->matchCount(), 2);
        QCOMPARE(page->currentMatch(), 0);
    }
    void serviceAnswersBeforeDialogs()
    {
        const QString invalid = m_home.filePath(QStringLiteral("absent from service.pdf"));
        const QString valid = makeDocument(QStringLiteral("service.pdf"));
        ReaderWindow window;
        ReaderService service(&window);
        bool answered = false;
        bool warned = false;
        bool answeredFirst = false;
        QTimer dismiss;
        connect(&dismiss, &QTimer::timeout, this, [&] {
            auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
            if (!box || warned)
                return;
            warned = true;
            answeredFirst = answered;
            box->close();
        });
        dismiss.start(10);
        service.Open({invalid, valid});
        answered = true;
        QTRY_VERIFY(warned);
        QVERIFY(answeredFirst);
        QTRY_VERIFY(pageFor(window, valid));
        QTRY_VERIFY(window.isVisible());
    }
    void rejectsMissingAndNonPdf()
    {
        DocumentPage missing;
        QVERIFY(!missing.open(m_home.filePath(QStringLiteral("absent.pdf"))));
        QVERIFY(!missing.error().isEmpty());
        const QString path = m_home.filePath(QStringLiteral("invalid.pdf"));
        QFile file(path);
        QVERIFY(file.open(QIODevice::WriteOnly));
        file.write("this is not a PDF");
        file.close();
        DocumentPage invalid;
        QVERIFY(!invalid.open(path));
        QVERIFY(!invalid.error().isEmpty());
    }
    void secondProcessReusesTabs()
    {
        auto bus = QDBusConnection::sessionBus();
        QVERIFY(bus.isConnected());
        QVERIFY(bus.registerService(QStringLiteral("org.openkaryon.Reader")));
        ReaderWindow window;
        ReaderService service(&window);
        QVERIFY(bus.registerObject(QStringLiteral("/org/openkaryon/Reader"), &service,
                                   QDBusConnection::ExportScriptableSlots));
        const QString first = makeDocument(QStringLiteral("first.pdf"));
        const QString second = makeDocument(QStringLiteral("second.pdf"));
        window.openFiles({first});
        QCOMPARE(window.findChildren<DocumentPage *>().size(), 1);
        QProcess child;
        child.start(QString::fromUtf8(KARYO_READER_EXECUTABLE), {first, second});
        QVERIFY(child.waitForStarted());
        QTRY_COMPARE_WITH_TIMEOUT(child.state(), QProcess::NotRunning, 10000);
        QCOMPARE(child.exitStatus(), QProcess::NormalExit);
        QCOMPARE(child.exitCode(), 0);
        QTRY_COMPARE(window.findChildren<DocumentPage *>().size(), 2);
        QStringList opened;
        for (auto *page : window.findChildren<DocumentPage *>())
            opened.append(page->path());
        QVERIFY(opened.contains(first));
        QVERIFY(opened.contains(second));
        bus.unregisterObject(QStringLiteral("/org/openkaryon/Reader"));
        QVERIFY(bus.unregisterService(QStringLiteral("org.openkaryon.Reader")));
    }
};
QTEST_MAIN(ReaderTest)
#include "readertest.moc"
