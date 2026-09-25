import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';

class PushService {
  final FirebaseMessaging _fcm = FirebaseMessaging.instance;

  Future<void> init({required String tenantId, required String branchId}) async {
    await Firebase.initializeApp();
    await _fcm.requestPermission(alert: true, badge: true, sound: true);
    await _fcm.subscribeToTopic('tenant_${tenantId}_branch_$branchId');
    FirebaseMessaging.onMessage.listen(_handle);
    FirebaseMessaging.onMessageOpenedApp.listen(_handle);
  }

  void _handle(RemoteMessage m) {
    // Route via go_router by deep-link: m.data['route'] -> /approvals/:id
  }

  Future<String?> token() => _fcm.getToken();
  Future<void> subscribeTenant(String tenantId) => _fcm.subscribeToTopic('tenant_$tenantId');
  Future<void> unsubscribeTenant(String tenantId) => _fcm.unsubscribeFromTopic('tenant_$tenantId');
}
