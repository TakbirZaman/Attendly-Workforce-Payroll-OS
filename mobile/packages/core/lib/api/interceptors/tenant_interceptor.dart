import 'package:dio/dio.dart';

class TenantInterceptor extends Interceptor {
  final String tenantDomain;
  TenantInterceptor({required this.tenantDomain});
  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) {
    options.headers['X-Tenant-Domain'] = tenantDomain;
    handler.next(options);
  }
}
