package io.buferturn.app;

import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.security.GeneralSecurityException;
import javax.net.ssl.SSLException;

/** Messages never include an exception, URL, clipboard fragment or pairing secret. */
final class Feedback {
    static String error(Exception e,String fallback) {
        if (e instanceof Relay.Status) {
            int code = ((Relay.Status)e).code;
            switch (code) {
                case 401: case 403: return "Сервер отклонил код. Проверь код и разрешение на сервере.";
                case 404: return "Запись или адрес не найдены. Проверь адрес и обнови список.";
                case 409: return "Конфликт на сервере. Обнови общую ленту.";
                case 413: return "Сервер отклонил размер. Выбери запись до 5 МиБ.";
                case 429: case 503: return "Сервер занят. Попробуй чуть позже.";
                default:
                    if (code >= 300 && code < 400) return "Перенаправление запрещено. Укажи конечный HTTPS-адрес.";
                    return "Ответ сервера: " + code + ". Проверь адрес и повтори позже.";
            }
        }
        if (e instanceof SSLException) return "Не удалось проверить защищённое соединение. Проверь сертификат и время на телефоне.";
        if (e instanceof SocketTimeoutException) return "Сервер не ответил вовремя. Перед повтором проверь общую ленту.";
        if (e instanceof UnknownHostException || e instanceof SocketException)
            return "Нет связи с сервером. Проверь сеть и адрес. Локальная история доступна.";
        if (e instanceof GeneralSecurityException)
            return "Не получилось проверить защищённую запись. Проверь код и попробуй обновить список.";
        return fallback;
    }
}
