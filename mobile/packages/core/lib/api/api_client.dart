import 'package:dio/dio.dart';
import 'interceptors/auth_interceptor.dart';
import 'interceptors/tenant_interceptor.dart';
import 'interceptors/retry_interceptor.dart';

class ApiClient {
  final Dio dio;
  ApiClient({required String baseUrl, required String tenantDomain})
      : dio = Dio(BaseOptions(
          baseUrl: baseUrl,
          connectTimeout: const Duration(seconds: 10),
          receiveTimeout: const Duration(seconds: 20),
          headers: {'Content-Type': 'application/json'},
        )) {
    dio.interceptors.addAll([
      TenantInterceptor(tenantDomain: tenantDomain),
      AuthInterceptor(dio: dio),
      RetryInterceptor(dio: dio),
      LogInterceptor(requestBody: false, responseBody: false),
    ]);
  }
}
