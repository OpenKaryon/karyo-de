// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "remotesession.h"
#include "temporarydesktop.h"
#include <karyo/ui/window.h>
#include <QTimer>
#include <QPointer>

class QMimeData;
class QComboBox;
class QLineEdit;
class QSpinBox;
class QCheckBox;
class QLabel;
class QFrame;
class QStackedWidget;
class QVBoxLayout;
class RemoteCanvas;

class RemoteWindow final : public Karyo::Ui::KaryoWindow {
    Q_OBJECT
public:
    RemoteWindow();
    bool connectTo(const RemoteOptions &options, bool separateDesktop = false);
    bool showOnDesktop();
    bool returnToWindow();
    void disconnectRemote();
    RemoteSession *session() { return &m_session; }
    TemporaryDesktop *desktopController() { return &m_desktop; }
    RemoteCanvas *canvas() { return m_canvas; }
Q_SIGNALS:
    void presentationChanged();
protected:
    bool eventFilter(QObject *, QEvent *) override;
    void showEvent(QShowEvent *) override;
    void resizeEvent(QResizeEvent *) override;
    void closeEvent(QCloseEvent *) override;
private:
    QWidget *createForm();
    void refresh();
    void revealControls();
    void placeControls();
    void specialKeys(QWidget *anchor);
    void attemptDesktop();
    RemoteSession m_session;
    TemporaryDesktop m_desktop;
    RemoteOptions m_options;
    QStackedWidget *m_pages;
    QWidget *m_form;
    QWidget *m_view;
    QWidget *m_regularControls;
    QVBoxLayout *m_bodyLayout;
    RemoteCanvas *m_canvas;
    QFrame *m_controls;
    QLabel *m_title;
    QLabel *m_status;
    QLabel *m_overlayTitle;
    QLineEdit *m_host;
    QSpinBox *m_port;
    QLineEdit *m_username;
    QLineEdit *m_password;
    QComboBox *m_mode;
    QCheckBox *m_clipboard;
    QCheckBox *m_viewOnly;
    Karyo::Ui::PillButton *m_modeButton;
    Karyo::Ui::PillButton *m_reconnect;
    Karyo::Ui::PillButton *m_disconnect;
    Karyo::Ui::PillButton *m_overlayReconnect;
    QTimer m_hideControls;
    QByteArray m_windowGeometry;
    QString m_clipboardText;
    QPointer<const QMimeData> m_initialClipboard;
    bool m_requestedDesktop = false;
    bool m_closePending = false;
    bool m_windowFilter = false;
};
