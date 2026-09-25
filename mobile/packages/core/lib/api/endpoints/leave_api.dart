import 'package:dio/dio.dart';

class LeaveApi {
  final Dio dio;
  LeaveApi(this.dio);
  Future<Response> listTypes() => dio.get('/leave/types');
  Future<Response> myBalances({int? year}) => dio.get('/leave/balances/me', queryParameters: {if (year != null) 'year': year});
  Future<Response> apply(Map<String, dynamic> data) => dio.post('/leave/applications', data: data);
  Future<Response> myApplications({String? status, int page = 1}) =>
      dio.get('/leave/applications/me', queryParameters: {if (status != null) 'status': status, 'page': page});
  Future<Response> decide(String id, {required bool approve, String? comment}) =>
      dio.post('/leave/applications/$id/decision', data: {'approve': approve, 'comment': comment});
  Future<Response> cancel(String id) => dio.post('/leave/applications/$id/cancel');
}
