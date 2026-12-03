/* LibreEcho ARM32 Dropbear for debug images only: the WebUI-backed password
 * login of the release build plus public-key login, which the supervisor
 * points at the image's root key directory (-D) with root passwords off (-g).
 * Release images are built from localoptions.h, without public-key code. */
#ifndef LIBREECHO_DROPBEAR_LOCALOPTIONS_H
#define LIBREECHO_DROPBEAR_LOCALOPTIONS_H

#define DROPBEAR_SVR_PASSWORD_AUTH 1
#define DROPBEAR_SVR_PUBKEY_AUTH 1
#define DROPBEAR_SVR_PUBKEY_OPTIONS 0
#define DROPBEAR_CLI_PASSWORD_AUTH 0
#define DROPBEAR_CLI_PUBKEY_AUTH 0

#endif
