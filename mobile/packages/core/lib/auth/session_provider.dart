import 'package:flutter_riverpod/flutter_riverpod.dart';

class Session {
  final String jwt;
  final String tenantDomain;
  final String employeeId;
  final String companyId;
  Session({required this.jwt, required this.tenantDomain, required this.employeeId, required this.companyId});
  bool get isAuthenticated => jwt.isNotEmpty;
}

final sessionProvider = StateProvider<Session?>((ref) => null);
