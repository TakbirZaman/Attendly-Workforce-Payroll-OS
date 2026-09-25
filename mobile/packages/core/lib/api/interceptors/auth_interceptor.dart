import 'package:dio/dio.dart';
import '../../storage/secure_storage.dart';

class AuthInterceptor extends Interceptor {
  final Dio dio;
  final SecureStorage _storage = SecureStorage();
  AuthInterceptor({required this.dio});

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) async {
    final token = await _storage.readJwt();
    if (token != null) options.headers['Authorization'] = 'Bearer $token';
    handler.next(options);
  }

  @override
  void onError(DioException err, ErrorInterceptorHandler handler) async {
    if (err.response?.statusCode == 401) {
      final refresh = await _storage.readRefreshToken();
      if (refresh != null) {
        try {
          final res = await dio.post('/auth/refresh', data: {'refresh_token': refresh});
          final newToken = res.data['access_token'] as String;
          await _storage.writeJwt(newToken);
          final opts = err.requestOptions;
          opts.headers['Authorization'] = 'Bearer $newToken';
          final retry = await dio.fetch(opts);
          return handler.resolve(retry);
        } catch (_) {}
      }
    }
    handler.next(err);
  }
}
