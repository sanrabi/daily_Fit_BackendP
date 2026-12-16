# Workout push notifications

## Firebase and Apple setup

1. Enable Firebase Cloud Messaging for the DailyFit Firebase project.
2. In Firebase Console, configure the iOS app's APNs authentication key (or
   APNs certificates) and verify that the Firebase iOS app uses the same bundle
   identifier as the signed iOS application.
3. Keep the iOS app's Push Notifications capability, APNs registration, and
   notification permission configuration enabled. The app obtains its FCM
   registration token and sends it to the API below.
4. Configure the backend with Firebase Admin credentials using one of:
   - `FIREBASE_SERVICE_ACCOUNT_PATH`, pointing to a service-account JSON file
     mounted from a secret manager;
   - `GOOGLE_APPLICATION_CREDENTIALS`, pointing to a protected credential file;
   - Application Default Credentials on the hosting platform.

   For local development, the ignored `serviceAccountKey.json` file remains a
   fallback. Never commit that file, private keys, or credentials. Grant the
   runtime identity only the Firebase permissions it needs. When using
   Application Default Credentials, configure `GOOGLE_CLOUD_PROJECT` if the
   hosting environment does not provide the project ID. Firebase Admin
   credentials are used for both Firebase Authentication verification and FCM
   sending.

## Device token API

`POST /api/v1/notifications/device-token`

Requires the same Firebase ID-token bearer authentication as the other
authenticated API routes.

Request:

```json
{
  "fcmToken": "<current FCM registration token>"
}
```

Response (`200`):

```json
{
  "message": "Device token registered successfully"
}
```

The user UID comes only from the verified Firebase ID token; any UID in the
request body is ignored. The backend stores the current token and its update
timestamp on `users/{verifiedUid}`. Registering the same token again is
idempotent, and a refreshed token replaces the previous token for that user.
This storage model keeps one current device token per user; a later registration
from another device for that same user replaces it.

## Workout notification behavior

After a successful `PATCH /api/v1/workouts` update, the backend sends one visible
notification to the registered device:

- Title: `Workout logged`
- Body: `Your workout was added to today's activity.`

No notification is sent for nutrition, water, steps, profile, or other
operations. The request response retains the workout result and includes
`pushNotification`, which is `sent`, `not_registered`, or `failed`. A delivery
failure is logged without logging the token; the workout update itself remains
saved. The message uses the standard FCM notification/APNs alert and default
sound, and includes no custom data payload fields.
