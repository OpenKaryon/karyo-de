// SPDX-License-Identifier: GPL-3.0-or-later
#include "filetypes.h"
#include <QFile>
#include <QTemporaryDir>
#include <QTest>

class FileTypeTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void knownFormatsAndVirtualEntries()
    {
        QCOMPARE(FileType::forName(QStringLiteral("reads.FASTQ.gz")).label, QStringLiteral("FASTQ (gzip)"));
        QCOMPARE(FileType::forName(QStringLiteral("Snakefile")).glyph, QStringLiteral("file-code"));
        QCOMPARE(FileType::forName(QStringLiteral("sample.bam")).glyph, QStringLiteral("dna"));
        QCOMPARE(FileType::forName(QStringLiteral("sample.vcf")).label, QStringLiteral("VCF variants"));
        QCOMPARE(FileType::forName(QStringLiteral("table.tsv")).glyph, QStringLiteral("table"));
        QCOMPARE(FileType::forName(QStringLiteral("unmounted/project"), true).mimeType, QStringLiteral("inode/directory"));
        QCOMPARE(FileType::forName(QStringLiteral("nested/work.tar.gz")).glyph, QStringLiteral("file-archive"));
    }
    void compressedFormatsNameTheirCompression_data()
    {
        QTest::addColumn<QString>("name");
        QTest::addColumn<QString>("label");
        QTest::newRow("gzip") << QStringLiteral("calls.v1.vcf.gz") << QStringLiteral("VCF variants (gzip)");
        QTest::newRow("bgzip") << QStringLiteral("calls.vcf.bgz") << QStringLiteral("VCF variants (gzip)");
        QTest::newRow("bzip2") << QStringLiteral("reads.fastq.bz2") << QStringLiteral("FASTQ (bzip2)");
        QTest::newRow("zstd") << QStringLiteral("table.tsv.zst") << QStringLiteral("Tab-separated values (zstd)");
        QTest::newRow("uppercase") << QStringLiteral("READS.FASTQ.BZ2") << QStringLiteral("FASTQ (bzip2)");
    }
    void compressedFormatsNameTheirCompression()
    {
        QFETCH(QString, name);
        QFETCH(QString, label);
        QCOMPARE(FileType::forName(name).label, label);
    }
    void officeFilesUseDocumentAndTableIcons_data()
    {
        QTest::addColumn<QString>("name");
        QTest::addColumn<QString>("glyph");
        QTest::newRow("docx") << QStringLiteral("report.docx") << QStringLiteral("file-text");
        QTest::newRow("uppercase docx") << QStringLiteral("REPORT.FINAL.DOCX") << QStringLiteral("file-text");
        QTest::newRow("pptx") << QStringLiteral("slides.pptx") << QStringLiteral("file-text");
        QTest::newRow("odt") << QStringLiteral("report.odt") << QStringLiteral("file-text");
        QTest::newRow("pdf") << QStringLiteral("report.pdf") << QStringLiteral("file-text");
        QTest::newRow("xlsx") << QStringLiteral("budget.xlsx") << QStringLiteral("table");
        QTest::newRow("ods") << QStringLiteral("budget.ods") << QStringLiteral("table");
        QTest::newRow("xls") << QStringLiteral("budget.xls") << QStringLiteral("table");
        QTest::newRow("plain xml") << QStringLiteral("config.xml") << QStringLiteral("file-code");
    }
    void officeFilesUseDocumentAndTableIcons()
    {
        QFETCH(QString, name);
        QFETCH(QString, glyph);
        QCOMPARE(FileType::forName(name).glyph, glyph);
    }
    void virtualClassificationDoesNotInspectContents()
    {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const QString path = dir.filePath(QStringLiteral("unknown"));
        QFile file(path);
        QVERIFY(file.open(QIODevice::WriteOnly));
        file.write("This extensionless file contains text for MIME sniffing.\n");
        file.close();
        QCOMPARE(FileType::forName(path).mimeType, QStringLiteral("application/octet-stream"));
        QCOMPARE(FileType::of(QFileInfo(path)).mimeType, QStringLiteral("text/plain"));
    }
};
QTEST_MAIN(FileTypeTest)
#include "filetypetest.moc"
