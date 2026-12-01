class NotificationManager {
    constructor() {
        this.permission = null;
        this.icon = '/static/icons/icon-192.png';
        this.hasRequestedPermission = false;
        this.init();
    }

    init() {
        if ('Notification' in window) {
            this.permission = Notification.permission;
            this.checkAndRequestPermission();
        }
    }

    checkAndRequestPermission() {
        if (this.permission !== 'granted' && this.permission !== 'denied') {
            const stored = localStorage.getItem('pycloud_notification_requested');
            if (!stored) {
                this.requestPermission();
            }
        }
    }

    requestPermission() {
        if ('Notification' in window) {
            Notification.requestPermission().then((status) => {
                this.permission = status;
                this.hasRequestedPermission = true;
                localStorage.setItem('pycloud_notification_requested', 'true');
            });
        }
    }

    canNotify() {
        return 'Notification' in window && this.permission === 'granted';
    }

    sendNotification(title, body, options = {}) {
        if (!this.canNotify()) {
            return;
        }

        const defaultOptions = {
            icon: this.icon,
            badge: this.icon,
            requireInteraction: false,
            silent: false
        };

        const notificationOptions = { ...defaultOptions, ...options };

        try {
            const notification = new Notification(title, notificationOptions);

            notification.addEventListener('click', () => {
                window.focus();
                notification.close();
            });

            if (!notificationOptions.requireInteraction) {
                setTimeout(() => {
                    notification.close();
                }, 5000);
            }

            return notification;
        } catch (error) {
            console.error('Failed to send notification:', error);
            return null;
        }
    }

    sendDownloadComplete(fileName) {
        this.sendNotification(
            '下载完成',
            `${fileName} 已下载完成`,
            { tag: 'download' }
        );
    }

    sendSubtitleComplete(fileName) {
        this.sendNotification(
            '字幕生成完成',
            `${fileName} 的字幕已生成`,
            { tag: 'subtitle' }
        );
    }

    sendTranscodeComplete(fileName) {
        this.sendNotification(
            '转码完成',
            `${fileName} 已转码完成`,
            { tag: 'transcode' }
        );
    }
}

function registerServiceWorker() {
    if ('serviceWorker' in navigator) {
        window.addEventListener('load', () => {
            navigator.serviceWorker.register('/static/service-worker.js', { updateViaCache: 'none' })
                .then((registration) => {
                    console.log('ServiceWorker registered: ', registration.scope);

                    registration.addEventListener('updatefound', () => {
                        const newWorker = registration.installing;
                        newWorker.addEventListener('statechange', () => {
                            if (newWorker.state === 'installed' && navigator.serviceWorker.controller) {
                                if (confirm('有新版本可用，是否刷新页面？')) {
                                    window.location.reload();
                                }
                            }
                        });
                    });
                })
                .catch((registrationError) => {
                    console.log('ServiceWorker registration failed: ', registrationError);
                });
        });
    }
}

function initApp() {
    window.notificationManager = new NotificationManager();
    registerServiceWorker();
}

document.addEventListener('DOMContentLoaded', initApp);

window.NotificationManager = NotificationManager;