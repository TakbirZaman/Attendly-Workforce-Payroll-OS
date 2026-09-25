import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class SecureStorage {
  static const _jwtKey = 'jwt_access';
  static const _refreshKey = 'jwt_refresh';
  static const _tenantKey = 'tenant_domain';
  final _s = const FlutterSecureStorage();
  Future<String?> readJwt() => _s.read(key: _jwtKey);
  Future<void> writeJwt(String v) => _s.write(key: _jwtKey, value: v);
  Future<String?> readRefreshToken() => _s.read(key: _refreshKey);
  Future<void> writeRefresh(String v) => _s.write(key: _refreshKey, value: v);
  Future<String?> readTenant() => _s.read(key: _tenantKey);
  Future<void> writeTenant(String v) => _s.write(key: _tenantKey, value: v);
  Future<void> clear() => _s.deleteAll();
}
